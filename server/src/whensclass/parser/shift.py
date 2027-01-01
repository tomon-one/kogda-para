"""Проверка сдвигов по содержимому ячеек, предыдущему снимку и истории групп."""

from __future__ import annotations

import dataclasses
import logging
import re
from datetime import date

from ..domain.models import ChangedAgainstPrevious, Lesson, Snapshot, SourceFormatChanged

log = logging.getLogger(__name__)

_NAME = r"[А-ЯЁ][а-яё]+"
FIO_RE = re.compile(
    rf"{_NAME}(?:-{_NAME})?\s+(?:{_NAME}\s+{_NAME}|[А-ЯЁ]\.\s*[А-ЯЁ]\.?)"
)

# Сдвиг строк внутри листа можно пропустить при сверке одних заголовков.
# Признак сдвига — у нескольких групп подряд появились пары соседей с одинаковым
# смещением до четырёх блоков в любую сторону.
#
# Для общих дат сравниваем пары по номерам с предыдущим снимком (PREV_RUN_REJECT).
# Для новой недели сравниваем занятия дня с историей обеих групп (SHIFT_RUN_REJECT).
# Если совпадений только с соседом больше, серия растёт. Преобладание своих пар
# прерывает её. Ничья, включая пустые дни и общие лекции, не меняет счёт.
#
# В 225 парах последовательных версий листа максимальная серия равна 1 для сверки
# с предыдущим снимком и 3 для истории. При искусственном сдвиге на 1–4 блока
# серии достигали 2–150 и 4–140 соответственно. Малые сдвиги требуют отдельной
# проверки перед рассылкой.
PREV_RUN_REJECT = 3
SHIFT_RUN_REJECT = 6
SHIFT_OFFSETS = (-4, -3, -2, -1, 1, 2, 3, 4)
# При сдвиге на строку ФИО попадает на место предмета. При сдвиге на две строки
# меняются номера пар сразу в нескольких днях. В контрольных версиях такое изменение
# затрагивало максимум один день группы, при искусственном сдвиге — 4–6.
NAME_SUBJECTS_REJECT = 3
VERTICAL_DAYS_REJECT = 3
# Перенос недели одной группы возможен при обычной правке. В этом случае достаточно
# предупреждения, даже если в колонке несколько групп.
VERTICAL_SHIFTED_COLUMNS_REJECT = 2
# В контрольных версиях за один день затронуто до 4 групп, при сдвиге — 21 или 135.
VERTICAL_GROUPS_REJECT = 10
# Новые предметы встречаются и при обычной правке, поэтому их доля даёт только предупреждение.
SHIFT_WARN_SHARE = 0.25
SHIFT_ROW_WARN_SHARE = 0.35
SHIFT_MIN_GROUPS = 20
SHIFT_MIN_LESSONS_TODAY = 3
SHIFT_MIN_HISTORY = 10


def _trace(lesson: Lesson) -> tuple[str, tuple[str, ...]]:
    return " ".join(lesson.subject.lower().split()), lesson.teachers


Seed = dict[str, set[tuple[str, tuple[str, ...]]]]


def shift_seed(previous: Snapshot | None, current: Snapshot) -> Seed:
    """Начальная история групп для проверки первой недели листа.

    Подходит снимок с общими датами или с перерывом не больше трёх дней.
    После каникул состав предметов мог измениться у многих групп одновременно.
    """
    if previous is None or not previous.dates or not current.dates:
        return {}
    same = set(previous.dates) & set(current.dates)
    gap = (min(current.dates) - max(previous.dates)).days
    if not same and not 0 <= gap <= 3:
        return {}
    return {
        gid: {_trace(x) for lessons in by_date.values() for x in lessons}
        for gid, by_date in previous.schedule.items()
    }


def check_shift(
    snapshot: Snapshot, seed: Seed | None = None, previous: Snapshot | None = None
) -> list[str]:
    """Проверяет сдвиги в одном листе до объединения снимков с разной раскладкой.

    Общие даты сравниваются с `previous`. История пополняется после каждого дня,
    чтобы не пересчитывать каждый раз все предыдущие дни.

    Возвращает предупреждения о незнакомых занятиях и вертикальном сдвиге
    в одной колонке, если оснований отклонить лист нет.
    """
    seed = seed or {}
    first: dict[int, str] = {}
    for group in snapshot.groups:
        first.setdefault(group.column, group.id)
    order = [first[c] for c in sorted(first)]
    names = {g.id: g.name for g in snapshot.groups}
    _check_name_subjects(snapshot)
    suspicions: list[str] = []
    if previous is not None:
        _judge_against_previous(snapshot, previous, order, names)
        suspicions += _check_vertical(snapshot, previous, names)
    history = {gid: set(seed.get(gid, ())) for gid in snapshot.schedule}
    for day in snapshot.dates:
        _judge_neighbours(snapshot, day, history, order, names)
        suspicions += _warn_strangers(snapshot, day, history)
        for gid, by_date in snapshot.schedule.items():
            history[gid].update(_trace(x) for x in by_date.get(day, []))
    return suspicions


def _shift_message(votes: int, start: str, day: date, k: int, how: str) -> str:
    side = "правее" if k > 0 else "левее"
    word = "колонку" if abs(k) == 1 else "колонки"
    return (
        f"{day} похоже на сдвиг колонок: у {votes} групп подряд, начиная с {start}, "
        f"пары соседа на {abs(k)} {word} {side} ({how})"
    )


def _series(
    order: list[str], k: int, score, threshold: int, names: dict[str, str], day: date, how: str,
    error: type[SourceFormatChanged] = SourceFormatChanged,
) -> None:
    """Проверяет длину серии групп с преобладанием совпадений у соседей."""
    votes, start = 0, None
    for i, gid in enumerate(order):
        j = i + k
        if not 0 <= j < len(order):
            continue
        theirs, own = score(gid, order[j])
        if theirs > own:
            votes += 1
            start = start or gid
            if votes >= threshold:
                raise error(_shift_message(votes, names.get(start, start), day, k, how))
        elif own > theirs:
            votes, start = 0, None


def _judge_neighbours(
    snapshot: Snapshot, day: date, history: dict[str, set], order: list[str], names: dict[str, str]
) -> None:
    """Отклоняет лист при серии совпадений с историей соседних групп за один день."""
    traces = {
        gid: [_trace(x) for x in snapshot.schedule.get(gid, {}).get(day, [])] for gid in order
    }

    def score(gid: str, neighbour: str) -> tuple[int, int]:
        mine, theirs = history[gid], history[neighbour]
        day_traces = traces[gid]
        return (
            sum(1 for x in day_traces if x in theirs and x not in mine),
            sum(1 for x in day_traces if x in mine and x not in theirs),
        )

    for k in SHIFT_OFFSETS:
        _series(order, k, score, SHIFT_RUN_REJECT, names, day, "по истории групп")


def _slots(snapshot: Snapshot, gid: str, day: date) -> dict[int, Lesson]:
    return {x.number: x for x in snapshot.schedule.get(gid, {}).get(day, [])}


def _telling(lessons: dict[int, Lesson]):
    """Для сравнения нужны преподаватель, аудитория или ссылка.

    Без этих признаков «Учебная практика» выглядит одинаково у соседних групп.
    """
    return ((n, x) for n, x in lessons.items() if x.teachers or x.room or x.url)


def _judge_against_previous(
    snapshot: Snapshot, previous: Snapshot, order: list[str], names: dict[str, str]
) -> None:
    """Проверяет совпадение номеров и содержания пар с соседней группой в прежнем снимке."""
    for day in sorted(set(snapshot.dates) & set(previous.dates)):
        new = {gid: _slots(snapshot, gid, day) for gid in order}
        old = {gid: _slots(previous, gid, day) for gid in order}

        def score(gid: str, neighbour: str) -> tuple[int, int]:
            mine, theirs = old[gid], old[neighbour]
            lessons = list(_telling(new[gid]))
            return (
                sum(1 for n, x in lessons if theirs.get(n) == x and mine.get(n) != x),
                sum(1 for n, x in lessons if mine.get(n) == x and theirs.get(n) != x),
            )

        for k in SHIFT_OFFSETS:
            _series(
                order, k, score, PREV_RUN_REJECT, names, day, "против прежней версии",
                ChangedAgainstPrevious,
            )


def neighbour_runs(
    snapshot: Snapshot, previous: Snapshot, since: date, min_run: int = 2, *, until: date | None = None,
) -> set[str]:
    """Ищет сдвиги с `since` по правилу `_judge_against_previous` с порогом `min_run`.

    Более низкий порог позволяет приостановить рассылку затронутым группам
    даже при небольшом сдвиге, который не привёл к отклонению всего листа.
    """
    first: dict[int, str] = {}
    members: dict[int, list[str]] = {}
    for group in snapshot.groups:
        first.setdefault(group.column, group.id)
        members.setdefault(group.column, []).append(group.id)
    order = [first[c] for c in sorted(first)]
    found: set[str] = set()
    for day in sorted(set(snapshot.dates) & set(previous.dates)):
        if day < since or (until is not None and day > until):
            continue
        new = {gid: _slots(snapshot, gid, day) for gid in order}
        old = {gid: _slots(previous, gid, day) for gid in order}
        for k in SHIFT_OFFSETS:
            run: list[str] = []
            for i, gid in enumerate(order):
                j = i + k
                if not 0 <= j < len(order):
                    continue
                mine, theirs = old[gid], old[order[j]]
                lessons = list(_telling(new[gid]))
                t = sum(1 for n, x in lessons if theirs.get(n) == x and mine.get(n) != x)
                o = sum(1 for n, x in lessons if mine.get(n) == x and theirs.get(n) != x)
                if t > o:
                    run.append(gid)
                elif o > t:  # ничья серию не рвёт, как в `_series`
                    if len(run) >= min_run:
                        found.update(run)
                    run = []
            if len(run) >= min_run:
                found.update(run)
    # Если в колонке несколько групп, сдвиг затрагивает их все.
    column_of = {gid: c for c, gid in first.items()}
    return {gid for f in found for gid in members[column_of[f]]}


def vertical_groups(
    snapshot: Snapshot, previous: Snapshot, *, since: date | None = None, until: date | None = None,
) -> set[str]:
    """Группы с вертикальным сдвигом в одной колонке.

    `_check_vertical` может принять такой лист с предупреждением. Уведомления
    для этих групп приостанавливаются, чтобы не сообщить неверные номера пар.
    """
    column = {g.id: g.column for g in snapshot.groups}
    shifted = {
        column.get(gid)
        for gid, (_, days) in _vertical_shifts(snapshot, previous)[1].items()
        if any((since is None or day >= since) and (until is None or day <= until) for day in days)
    }
    return {g.id for g in snapshot.groups if g.column in shifted}


def _vertical_shifts(
    snapshot: Snapshot, previous: Snapshot
) -> tuple[dict[tuple[date, int], list[str]], dict[str, tuple[int, list[date]]]]:
    """Сдвиги по дню и шагу, а также по группе для серий от VERTICAL_DAYS_REJECT дней."""
    common = sorted(set(snapshot.dates) & set(previous.dates))
    same_day: dict[tuple[date, int], list[str]] = {}
    shifted: dict[str, tuple[int, list[date]]] = {}
    for gid in snapshot.schedule:
        for step in (-2, -1, 1, 2):
            days = []
            for day in common:
                new, old = _slots(snapshot, gid, day), _slots(previous, gid, day)
                if new == old or len(new) < 2:
                    continue
                # При вертикальном сдвиге меняется номер пары. Сравниваем остальные поля.
                hit = sum(
                    1 for n, x in new.items()
                    if n + step in old and _same_but_number(old[n + step], x)
                )
                if hit >= 2 and hit >= len(new) - 1:
                    days.append(day)
                    same_day.setdefault((day, step), []).append(gid)
            if len(days) >= VERTICAL_DAYS_REJECT:
                shifted[gid] = (step, days)
                break  # одна группа — одна строка, даже если сошлись два шага
    return same_day, shifted


def _check_vertical(snapshot: Snapshot, previous: Snapshot, names: dict[str, str]) -> list[str]:
    """Проверяет сдвиг пар на один или два номера относительно прежнего снимка.

    Одна колонка с несколькими днями даёт предупреждение. Для отклонения достаточно
    нескольких колонок или массового сдвига в один день.
    """
    column = {g.id: g.column for g in snapshot.groups}
    same_day, found = _vertical_shifts(snapshot, previous)
    shifted: dict[object, str] = {}
    for gid, (step, days) in found.items():
        shifted.setdefault(
            column.get(gid, gid),
            f"у группы {names.get(gid, gid)} пары съехали на {abs(step)} "
            f"{'номер' if abs(step) == 1 else 'номера'} "
            f"{'вверх' if step > 0 else 'вниз'} на {len(days)} днях с {days[0]} — "
            "похоже на сдвиг ячеек по вертикали"
        )
    for (day, step), gids in sorted(same_day.items()):
        if len(gids) >= VERTICAL_GROUPS_REJECT:
            raise ChangedAgainstPrevious(
                f"{day} у {len(gids)} групп, начиная с {names.get(gids[0], gids[0])}, пары "
                f"съехали на {abs(step)} {'номер' if abs(step) == 1 else 'номера'} — похоже "
                "на сдвиг ячеек по вертикали"
            )
    if len(shifted) >= VERTICAL_SHIFTED_COLUMNS_REJECT:
        raise ChangedAgainstPrevious("; ".join(list(shifted.values())[:2]))
    for message in shifted.values():
        log.warning("%s — в одной колонке, лист принят, но присмотреться", message)
    return list(shifted.values())


def _same_but_number(a: Lesson, b: Lesson) -> bool:
    return dataclasses.replace(a, number=b.number) == b


def _check_name_subjects(snapshot: Snapshot) -> None:
    """ФИО вместо названий у нескольких пар за день указывают на сдвиг на одну строку."""
    per_day: dict[date, list[str]] = {}
    for by_date in snapshot.schedule.values():
        for day, lessons in by_date.items():
            for lesson in lessons:
                if FIO_RE.fullmatch(lesson.subject):
                    per_day.setdefault(day, []).append(lesson.subject)
    for day, found in sorted(per_day.items()):
        if len(found) >= NAME_SUBJECTS_REJECT:
            raise SourceFormatChanged(
                f"{day} у {len(found)} пар вместо названия ФИО ({found[0]!r}…) — похоже на "
                "сдвиг ячеек на строку"
            )


def _warn_strangers(snapshot: Snapshot, day: date, history: dict[str, set]) -> list[str]:
    """Массовое появление незнакомых пар требует проверки.

    Возможны как сдвиг без совпадений с соседями, так и обычная неделя практики
    или классный час. Служба предупреждает владельца и сохраняет расписание.
    """
    found: list[str] = []
    compared = 0
    strangers: list[str] = []
    rows: dict[int, list[int]] = {}
    for gid, by_date in snapshot.schedule.items():
        today = by_date.get(day, [])
        known = history[gid]
        if len(known) < SHIFT_MIN_HISTORY:
            continue
        for lesson in today:
            cell = rows.setdefault(lesson.number, [0, 0])
            cell[0] += 1
            if _trace(lesson) not in known:
                cell[1] += 1
        if len(today) < SHIFT_MIN_LESSONS_TODAY:
            continue
        compared += 1
        if not ({_trace(x) for x in today} & known):
            strangers.append(gid)
    for number, (seen, unknown) in sorted(rows.items()):
        if seen >= SHIFT_MIN_GROUPS and unknown / seen > SHIFT_ROW_WARN_SHARE:
            found.append(
                f"{number}-я пара {day}: у {unknown} групп из {seen} незнакомый предмет"
            )
    if compared >= SHIFT_MIN_GROUPS and len(strangers) / compared > SHIFT_WARN_SHARE:
        found.append(
            f"{day}: у {len(strangers)} групп из {compared} ни одного знакомого предмета "
            f"({', '.join(strangers[:3])})"
        )
    for message in found:
        log.warning("%s — не сдвиг по соседям, но присмотреться", message)
    return found
