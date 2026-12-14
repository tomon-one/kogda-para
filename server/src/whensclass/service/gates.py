"""Ворота обновления: новый снимок против прежнего принятого.

Лист разобрался без ошибок формата, но похож на поломку, если сравнить его с
прежним: группы пропали толпой, выложенный день опустел, над колонкой с парами
пропало имя, сегодняшний день исчез. Такой лист не принимается; после
каникул пропажа групп — только подозрение для тревоги.
"""

from __future__ import annotations

import datetime as dt
import re
from collections.abc import Callable, Mapping

from ..domain.models import ChangedAgainstPrevious, a1_column
from ..parser.calendar import HOLIDAYS as CALENDAR_HOLIDAYS
from ..parser.calendar import PRACTICE, SESSION
from ..sources import sheet_index

# Набор групп упал больше чем на 30 % между двумя снимками одного и того же
# листа — это не «колледж убрал группы», а сломанный заголовок: 105 из 187
# групп проходят порог в сто, и 80 групп молча получают 404. Самая крупная
# когорта (-926) — 28 % от всех, уход целого курса под отказ не попадает.
MAX_GROUP_DROP = 0.3
# Выложенный день, опустевший у стольких групп — не меньше DAY_EMPTIED_COUNT
# и доли DAY_EMPTIED_SHARE, — отказ (`_check_days_emptied`). Честно за заход
# день опустевает целиком максимум у 2 групп (архив 14–29.09), а при пороге
# 30 % четверть очищенного листа прошла бы валом «убрали». У дней,
# где пары были меньше чем у DAY_EMPTIED_MIN_GROUPS групп, не проверяется:
# суббота у пары десятков групп опустеет и честно.
DAY_EMPTIED_SHARE = 0.1
DAY_EMPTIED_COUNT = 12
DAY_EMPTIED_MIN_GROUPS = 20
# Официальные праздники (ст. 112 ТК РФ): опустевший в них день — колледж убрал
# пары, а не вырезал день. Переносы выходных каждый год свои и сюда не входят:
# их ловит «день пуст у всех», см. `cleared_ok`.
HOLIDAYS = {(1, d) for d in range(1, 9)} | {(2, 23), (3, 8), (5, 1), (5, 9), (6, 12), (11, 4)}
_EXAM_MARK = re.compile(r"(?:^|[\s(])экзамен\)?\s*$", re.IGNORECASE)


def _check_group_drop(previous, current) -> str | None:
    """Отказ, если группы пропали толпой при тех же датах или на соседней
    неделе.

    Новый лист, впервые увиденный сразу первым (колледж выложил его в
    понедельник утром), с прежним дат не делит, поэтому соседний лист — зазор
    до трёх дней, как у `shift_seed`, — сверяется так же. После каникул состав
    законно другой: там — подозрение строкой, для тревоги, а не отказ.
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
    """Отказ, если на уже выложенном дне (сегодня и дальше) пары пропали
    целиком у многих групп.

    Так выглядит день, вырезанный вместо копирования или очищенный по ошибке:
    лист проходит все пороги объёма, а подписчикам сайта в том же заходе ушло
    бы «убрали N пару», и вторым валом — «добавилась», когда колледж вернёт
    день. Честно за заход пары убирают у 12 групп из 190 (15.09, архив
    14–28.09). Если колледж правда отменил день — рычаг accept-next.

    Сверка с календарём нужна только у групп, потерявших пары. Отсутствие
    даты в листе по-прежнему проверяется: календарь не подтверждает вырезанные строки.
    Праздник (`HOLIDAYS`) не проверяется. Будущий день, пустой в новом листе у
    всех групп, пропускается, если `cleared_ok(day)` — решает служба: такой
    день бывает и выходным, и стёртым по ошибке на пять минут. Сегодняшний не
    пропускается: ошибка здесь — пустой день у всех без плашки. Вопрос задаётся
    обо всех днях сразу, поэтому отказ бросается после цикла: неделя,
    очищенная разом, ждёт один час, а не по часу на день.
    """
    if previous is None:
        return
    # День, вырезанный строками вместе с датой, пропадает из листа целиком, и
    # сверка пересечения дат ниже его не видит. Только внутри нового листа:
    # хвост, отрезанный в новый лист, — законный перенос.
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
        # День, который прежний снимок не прочитал, держался на парах ещё более
        # раннего: это не то, что стояло в листе, и сверять с ним нечего.
        had = [
            g.id for g in previous.groups
            if _had_read(previous, g.id, day)
        ]
        if len(had) < DAY_EMPTIED_MIN_GROUPS:
            continue
        # Следующий лист выпал из окна, а в текущем на его даты — пустой
        # каркас: пары этих дней приходили из выпавшего, и «опустели» они
        # вместе с ним, а не вырезаны.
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
    """Пары дня пришли из выпавшего листа: в текущем на него пустой каркас, а
    прежний снимок брал день из другого листа. День того же листа, стёртый у
    всех, — не выпавший лист, а вырезанный день."""
    if any(current.schedule.get(g.id, {}).get(day) for g in current.groups):
        return False
    was, now = previous.places.get(day), current.places.get(day)
    return was is None or now is None or was.gid != now.gid


# Сколько учебных дней вперёд должна была держать группа, чтобы «всё пропало»
# было событием, а не концом её недели.
GROUP_EMPTIED_MIN_DAYS = 3


def groups_emptied(
    previous, current, today: dt.date, dropped: bool = False, *,
    calendar: Callable[[str], Mapping[str, str] | None] | None = None,
) -> list[tuple[str, dt.date, int]]:
    """Группы, у которых пропали все пары на будущее: (имя, первый день, дней).

    Одна группа — ниже порогов «день опустел», и лист принимается: колонку,
    стёртую до конца семестра, группа молча получила бы пустыми неделями. Отказывать из-за одной группы нельзя —
    группу и правда могут расформировать, — поэтому это тревога, а не отказ.
    Дни, которые прежний снимок не прочитал, не считаются: там держались
    прежние пары, а не то, что стояло в листе.
    """
    if previous is None:
        return []
    days = sorted(d for d in set(previous.dates) & set(current.dates) if d >= today)
    # Выпал следующий лист — дни пустого каркаса в текущем опустели у всех
    # вместе с ним, а не стёрты у группы (как в `_check_days_emptied`).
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
        # Пропавшее — хвост: дни после последнего, где пары ещё есть.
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
    """Отказ, если группа пропала, а её колонка на месте и с парами.

    Так выглядит стёртое или испорченное имя в главном заголовке, которого
    нет и в повторных: блок разбирается безымянным, и группа молча ушла бы в
    404 при ok. Пропажа одной группы не доходит до `_check_group_drop`, а
    колонка с парами — не убранная группа.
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
    """У группы в прежнем снимке были пары этого дня, прочитанные из листа. День,
    который прежний снимок не прочитал, держался на парах ещё более раннего: это
    не то, что стояло в листе, и сверять с ним нечего."""
    return bool(previous.schedule.get(gid, {}).get(day)) and day not in previous.unread.get(gid, {})


def _check_today_kept(previous, current, today: dt.date) -> None:
    """Прежний снимок знал сегодняшний день, новый — нет: это не обновление.

    Так выглядит подмена рабочего листа соседним: gid умер (или Google
    ответил 400), поиск не нашёл лист на сегодня и взял «ближайший» — и
    телефоны увидели бы «пар нет» при ok там, где минуту назад были пары.
    """
    if previous is None or today not in previous.dates or today in current.dates:
        return
    raise sheet_index.SheetNotFound(
        f"новый набор листов ({current.sheet_title!r}) не покрывает {today}, прежний покрывал"
    )


def _hold_unread(snapshot, before) -> None:
    """Непрочитанные дни групп — прежними парами, если прежний снимок их знал.

    Знал без пар — день пустой, но знакомый: прежние версии клиентов получат
    его как раньше, новые — с пометкой «не прочитан» (`_unread_mark`). Не знал
    (неделя пришла впервые) — прежним версиям край встаёт перед ним.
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
