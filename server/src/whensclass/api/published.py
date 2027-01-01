"""Границы опубликованного расписания для листа, группы и преподавателя.

Колледж сначала добавляет даты, затем пары по группам. Эти границы нужны
для `cov` в API, сверки с листом преподавателей и поиска листа.
"""

from __future__ import annotations

from collections import Counter
from datetime import date, timedelta

from ..config import settings
from ..domain.models import Snapshot
from ..domain.teachers import TeacherIndex

# Число групп с парами сравнивается с максимумом по листу. Для будней доля обычно
# 0,85–1,0, для суббот от 0,65, у незаполненных дней около 0,03. Сравнение по дням
# недели не подходит для листов с одной неделей.
FILLED_SHARE = 0.5


# Если расписание есть почти у всех групп, пустая колонка обычно означает свободный день.
ALMOST_ALL_SHARE = 0.9


Filling = tuple[Counter[date], int]


# Такой же перерыв в публикациях мониторинг считает каникулами.
HOLIDAY = timedelta(days=7)


def health(snapshot: Snapshot | None, refresher, today: date) -> dict:
    status = refresher.status
    reason = note = None
    if snapshot is None:
        reason = "расписание ещё не загружено"
    elif status != "ok":
        reason = f"не обновляется: {refresher.last_error or status}"
    else:
        unread = snapshot.unread_from(today)
        unexpected = {(gid, day) for gid, day in unread if gid not in settings.quiet_groups}
        coverage = snapshot.coverage
        busy, fullest = filling(snapshot)
        if unexpected:
            status = "stale"
            reason = "не прочитаны дни: " + snapshot.unread_summary(unexpected)
        elif coverage and today > coverage[1] + HOLIDAY:
            # Вероятные каникулы отмечаем в ответе без сигнала о сбое.
            note = f"лист кончился {coverage[1]}, нового нет — похоже, каникулы"
        # Воскресений в листах нет — это не повод для тревоги.
        elif today.weekday() != 6 and coverage and not (coverage[0] <= today <= coverage[1]):
            reason = f"лист покрывает {coverage[0]}—{coverage[1]}, а сегодня {today}"
        elif today in snapshot.dates and busy[today] < FILLED_SHARE * fullest:
            # Праздник и незаполненный день выглядят одинаково. Нужна ручная проверка.
            reason = (
                f"сегодня пары вписаны у {busy[today]} групп из {len(snapshot.groups)} — "
                "лист на сегодня не дописан или праздник"
            )
        elif unread:
            note = "не прочитаны дни известных групп: " + snapshot.unread_summary(unread)
    body = {"ok": reason is None, "status": status}
    if reason:
        body["reason"] = reason
    elif note:
        body["note"] = note
    return body


def published(snapshot: Snapshot, today: date | None, counts: Filling | None = None) -> list[date]:
    """Даты для `cov` в /v1/meta с учётом заполненности листа.

    Исключаем только незаполненные будущие дни подряд в конце листа, иначе
    виджет может сообщить об отсутствии пар до публикации. Пустая дата внутри
    недели остаётся в расписании, так как это может быть праздник.

    У групп и преподавателей свои границы (`group_published`, `teacher_published`).
    """
    dates = sorted(snapshot.dates)
    if today is None:
        return dates
    busy, fullest = counts if counts is not None else filling(snapshot)
    end = len(dates)
    while end:
        day = dates[end - 1]
        if day <= today or busy[day] >= FILLED_SHARE * fullest:
            break
        end -= 1
    return dates[:end]


def filling(snapshot: Snapshot) -> Filling:
    """Число групп с парами по дням и максимум по листу."""
    return snapshot.published_filling or snapshot.count_filling()


def _group_edge(
    snapshot: Snapshot, group_id: str, sheet: list[date], today: date, marks: bool = True
) -> date | None:
    """Последний опубликованный день группы или None.

    Колледж заполняет группы по очереди, иногда сразу на месяц. От последнего дня
    с парами добавляем оставшиеся дни той же недели в пределах `sheet`. Так свободная
    суббота попадает в расписание, а последующие пустые недели остаются за его границей.
    """
    by_date = snapshot.schedule.get(group_id, {})
    unread = snapshot.unread.get(group_id, {})
    written = {day for day, lessons in by_date.items() if lessons}
    last = max(written, default=None)
    if last is not None and sheet:
        week_end = last + timedelta(days=6 - last.weekday())
        last = max(last, min(week_end, sheet[-1]))
    if marks and last is not None:
        # `cov` должен быть непрерывным, поэтому добавляем только соседние непрочитанные
        # дни без продления до конца недели. Соседство по листу учитывает пропуск воскресенья.
        for day in sorted(unread):
            after = next((d for d in sheet if d > last), last + timedelta(days=1))
            if last < day <= max(after, last + timedelta(days=1)) and (not sheet or day <= sheet[-1]):
                last = day
    # Старый клиент примет непрочитанный день без прежних данных за день без пар.
    # Ограничиваем ответ перед первой такой датой начиная с сегодняшнего дня.
    unknown = [day for day, known in unread.items() if not known and day >= today]
    if not marks and unknown and last is not None:
        last = min(last, min(unknown) - timedelta(days=1))
    return last


def _upto(snapshot: Snapshot, edge: date | None) -> list[date]:
    return [day for day in sorted(snapshot.dates) if edge is not None and day <= edge]


def group_published(
    snapshot: Snapshot, group_id: str, today: date | None, marks: bool = True,
    counts: Filling | None = None,
) -> list[date]:
    """Дни листа, которые колледж уже выложил этой группе (`cov` группы)."""
    sheet = published(snapshot, today, counts)
    if today is None:
        return sheet
    return _upto(snapshot, _group_edge(snapshot, group_id, sheet, today, marks))


def teacher_published(
    snapshot: Snapshot, index: TeacherIndex, teacher_id: str, today: date | None,
    marks: bool = True,
    counts: Filling | None = None,
) -> list[date]:
    """Дни преподавателя до общей границы публикации его групп.

    Неполное расписание одной группы может скрыть часть занятий. Берём самую
    раннюю границу среди групп с парами у любого преподавателя с понедельника
    текущей недели. Так группы на длительной практике не ограничивают остальные.
    Если таких групп нет, учитываем все. Сегодня и прошедшие дни сохраняются.
    """
    if today is not None and counts is None:
        counts = filling(snapshot)
    sheet = published(snapshot, today, counts)
    groups = index.groups.get(teacher_id)
    if today is None or not groups or not sheet:
        return sheet
    monday = today - timedelta(days=today.weekday())
    current = [g for g in sorted(groups) if _alive_since(snapshot, g, monday)]
    edges = [_group_edge(snapshot, group, sheet, today, marks) for group in current or sorted(groups)]
    # Если почти все группы уже заполнены, пустая колонка может означать практику.
    # Такой день не должен ограничивать расписание преподавателя.
    busy, fullest = counts if counts is not None else filling(snapshot)
    done = next((d for d in reversed(sheet) if busy[d] >= ALMOST_ALL_SHARE * fullest), None)
    if done is not None:
        edges = [max(edge, done) if edge is not None else None for edge in edges]
    edge = min(today, sheet[-1])
    if None not in edges:
        edge = max(edge, min(edges))
    return _upto(snapshot, edge)


def _alive_since(snapshot: Snapshot, group: str, since: date) -> bool:
    """Есть ли у группы пары начиная с `since`."""
    return any(lessons for day, lessons in snapshot.schedule.get(group, {}).items() if day >= since)
