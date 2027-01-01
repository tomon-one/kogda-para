"""Проверка нового снимка относительно последнего принятого.

Даже корректный по формату лист может потерять группы, занятия целого дня
или имя над заполненной колонкой.
"""

from __future__ import annotations

import datetime as dt
import re
from collections.abc import Callable, Mapping

from ..domain.models import ChangedAgainstPrevious, a1_column
from ..parser.calendar import HOLIDAYS as CALENDAR_HOLIDAYS
from ..parser.calendar import PRACTICE, SESSION

# Абсолютный минимум в 100 групп пропустил бы сокращение со 187 до 105.
# Порог 30 % учитывает выпуск целого курса (до 28 % групп в контрольных данных).
MAX_GROUP_DROP = 0.3
# Для отклонения нужны одновременно минимальное число и доля групп, потерявших
# все занятия за день. Один порог 30 % пропустил бы очистку четверти листа.
# Проверка пропускает дни с малым числом групп, например субботы.
DAY_EMPTIED_SHARE = 0.1
DAY_EMPTIED_COUNT = 12
DAY_EMPTIED_MIN_GROUPS = 20
# На постоянные праздники (ст. 112 ТК РФ) отмена всех занятий ожидаема.
# Переносы выходных проверяются отдельно через `cleared_ok`.
HOLIDAYS = {(1, d) for d in range(1, 9)} | {(2, 23), (3, 8), (5, 1), (5, 9), (6, 12), (11, 4)}
_EXAM_MARK = re.compile(r"(?:^|[\s(])экзамен\)?\s*$", re.IGNORECASE)


def _check_group_drop(previous, current) -> str | None:
    """Проверяет массовое исчезновение групп при пересечении дат или перерыве до трёх дней.

    Как в `shift_seed`, соседние листы могут разделять выходные. После более долгого
    перерыва состав групп может измениться, поэтому достаточно предупреждения.
    """
    if previous is None or not previous.groups or not previous.dates or not current.dates:
        return None
    kept = {g.id for g in current.groups}
    lost = [g.name for g in previous.groups if g.id not in kept]
    if len(lost) <= MAX_GROUP_DROP * len(previous.groups):
        return None
    message = (
        f"пропало {len(lost)} групп из {len(previous.groups)}: "
        + ", ".join(lost[:10]) + ("…" if len(lost) > 10 else "")
    )
    gap = (min(current.dates) - max(previous.dates)).days
    if set(previous.dates) & set(current.dates) or 0 <= gap <= 3:
        raise ChangedAgainstPrevious(message)
    return f"новый лист после перерыва в {gap} дн.: {message}"


def _check_days_emptied(
    previous, current, today: dt.date, dropped: bool = False, cleared_ok=None, *,
    calendar: Callable[[str], Mapping[str, str] | None] | None = None,
    confirm_retyped: Callable[[dt.date, list[str]], bool] | None = None,
) -> None:
    """Отклоняет снимок при массовой пропаже занятий с сегодняшнего дня.

    Такая ошибка может пройти проверку объёма и вызвать ложные уведомления об отмене.
    Для сохранившихся дат учитываются праздники, календарь затронутых групп и сверка
    с листом преподавателей. Удаление строк вместе с датой проверяется отдельно.

    Полностью пустой будущий день может подтвердить `cleared_ok`. Для сегодняшнего
    дня это исключение не действует. Отказ откладывается до конца цикла, чтобы все
    пустые даты недели проходили период ожидания одновременно.
    """
    if previous is None:
        return
    # Удалённая дата не попадает в пересечение снимков. Проверяем только пропуски
    # внутри диапазона, так как последние дни могут перейти на новый лист.
    if current.dates:
        first, last = min(current.dates), max(current.dates)
        for day in sorted(set(previous.dates) - set(current.dates)):
            if day < today or not first < day < last:
                continue
            had = [
                g.id for g in previous.groups
                if _had_read(previous, g.id, day)
            ]
            if len(had) >= DAY_EMPTIED_MIN_GROUPS:
                raise ChangedAgainstPrevious(
                    f"{day} пропал из листа вместе с датой, а пары в нём были у {len(had)} "
                    "групп — похоже на вырезанные строки"
                )
    refused = None
    for day in sorted(set(previous.dates) & set(current.dates)):
        if day < today or (day.month, day.day) in HOLIDAYS:
            continue
        # Непрочитанные дни могли содержать пары из более раннего снимка.
        had = [
            g.id for g in previous.groups
            if _had_read(previous, g.id, day)
        ]
        if len(had) < DAY_EMPTIED_MIN_GROUPS:
            continue
        # При выпадении следующего листа в текущем могут остаться его даты без пар.
        # Это не означает, что колледж отменил занятия.
        if dropped and _from_dropped(previous, current, day):
            continue
        emptied = [gid for gid in had if not current.schedule.get(gid, {}).get(day)]
        everywhere = not any(current.schedule.get(g.id, {}).get(day) for g in current.groups)
        if everywhere and day > today and cleared_ok is not None and cleared_ok(day):
            continue
        threshold = max(DAY_EMPTIED_COUNT, DAY_EMPTIED_SHARE * len(had))
        if refused is not None or len(emptied) < threshold:
            continue
        lost = emptied
        if calendar is not None:
            day_key = day.isoformat()
            emptied = [
                gid for gid in emptied
                if not _calendar_explains_empty(
                    (calendar(gid) or {}).get(day_key), previous.schedule[gid][day],
                )
            ]
        if len(emptied) >= threshold and (confirm_retyped is None or not confirm_retyped(day, lost)):
            refused = ChangedAgainstPrevious(
                f"{day} у {len(emptied)} групп из {len(had)} пропали все пары — похоже на "
                "вырезанный или очищенный день"
            )
    if refused is not None:
        raise refused


def _calendar_explains_empty(state, lessons) -> bool:
    if state in {PRACTICE, CALENDAR_HOLIDAYS}:
        return True
    # Сессия объясняет исчезновение обычных занятий. Экзамен мог быть уже назначен.
    return state == SESSION and not any(
        _EXAM_MARK.search(lesson.subject) or _EXAM_MARK.search(lesson.kind or "")
        for lesson in lessons if not lesson.cancelled
    )


def _from_dropped(previous, current, day: dt.date) -> bool:
    """Проверяет, пришли ли прежние пары из листа, который вышел из окна.

    Если источник остался тем же, пустой день требует обычной проверки.
    """
    if any(current.schedule.get(g.id, {}).get(day) for g in current.groups):
        return False
    was, now = previous.places.get(day), current.places.get(day)
    return was is None or now is None or was.gid != now.gid


# Минимум будущих учебных дней позволяет отличить потерю расписания от конца недели.
GROUP_EMPTIED_MIN_DAYS = 3


def groups_emptied(
    previous, current, today: dt.date, dropped: bool = False, *,
    calendar: Callable[[str], Mapping[str, str] | None] | None = None,
) -> list[tuple[str, dt.date, int]]:
    """Для каждой группы с пропавшими занятиями возвращает имя, первую дату и число дней.

    Потеря одной колонки может означать расформирование группы и требует проверки,
    но не отклонения всего листа. Непрочитанные дни прошлого снимка не учитываются.
    """
    if previous is None:
        return []
    days = sorted(d for d in set(previous.dates) & set(current.dates) if d >= today)
    # Даты из выбывшего листа могут остаться без пар, как в `_check_days_emptied`.
    if dropped:
        days = [d for d in days if not _from_dropped(previous, current, d)]
    present = {g.id for g in current.groups}
    out = []
    for g in previous.groups:
        if g.id not in present:
            continue
        had = [
            d for d in days
            if _had_read(previous, g.id, d)
        ]
        now = current.schedule.get(g.id, {})
        # Учитываются пропуски только после последнего дня с занятиями.
        last = max((d for d in days if now.get(d)), default=None)
        lost = [d for d in had if last is None or d > last]
        if calendar and (states := calendar(g.id)):
            lost = [day for day in lost if states.get(day.isoformat()) not in {PRACTICE, CALENDAR_HOLIDAYS}]
        if len(lost) < GROUP_EMPTIED_MIN_DAYS:
            continue
        if any(d in current.unread.get(g.id, {}) for d in lost):
            continue
        out.append((g.name, lost[0], len(lost)))
    return out


def _check_lost_names(previous, current, gid: str | None) -> None:
    """Отклоняет лист, если группа исчезла, но в её безымянной колонке остались пары.

    Утрата одного заголовка не достигает порога `_check_group_drop`, хотя для самой
    группы приводит к ответу 404.
    """
    if previous is None or not current.unnamed or not gid:
        return
    if not (set(previous.dates) & set(current.dates)):
        return
    was = previous.sheet_columns.get(gid, {})
    kept = {g.id for g in current.groups}
    for group in previous.groups:
        column = was.get(group.id)
        if group.id not in kept and column in current.unnamed:
            raise ChangedAgainstPrevious(
                f"в главном заголовке у колонки {a1_column(column)} пропало имя группы "
                f"{group.name}, а пары под ним на месте ({current.unnamed[column]})"
            )


def _had_read(previous, gid: str, day: dt.date) -> bool:
    """Учитывает только занятия из самого листа без восстановления из старых снимков."""
    return bool(previous.schedule.get(gid, {}).get(day)) and day not in previous.unread.get(gid, {})


def _hold_unread(snapshot, before) -> None:
    """Восстанавливает непрочитанные дни из прежнего снимка, включая дни без пар.

    Новые клиенты получают пометку `_unread_mark`. Для старых версий граница
    публикации проходит до первого непрочитанного дня без прежних данных.
    """
    for gid, days in snapshot.unread.items():
        for day in days:
            known = (
                before is not None and day in before.dates and gid in before.schedule
                and before.unread.get(gid, {}).get(day, True)
            )
            lessons = before.schedule.get(gid, {}).get(day) if known else None
            if lessons:
                snapshot.schedule.setdefault(gid, {})[day] = list(lessons)
            days[day] = bool(known)
