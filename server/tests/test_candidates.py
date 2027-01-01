"""Отбор видимых листов с расписанием групп по названию и датам."""

import datetime as dt

from whensclass.sources.gsheets import SheetInfo
from whensclass.sources.sheet_index import candidates

DAY = dt.date(2026, 9, 14)


def sheets(*rows):
    return [
        SheetInfo(title=title, gid=str(number), hidden=hidden)
        for number, (title, hidden) in enumerate(rows, 1)
    ]


def titles(picked):
    return [sheet.title for sheet in picked]


def test_hidden_sheets_never_become_candidates():
    """Скрытые листы исключаются до загрузки."""
    book = sheets(
        ("расписание групп 14.-19.09", True),
        ("расписание групп 01.-05.09", False),
    )

    assert titles(candidates(book, DAY)) == ["расписание групп 01.-05.09"]


def test_sheets_that_are_not_schedules_are_dropped():
    book = sheets(
        ("Лист146", False),
        ("расписание групп 01.-05.09", False),
        ("2 курс", False),
    )

    assert titles(candidates(book, DAY)) == ["расписание групп 01.-05.09"]


def test_teachers_rooms_and_exams_are_not_ours():
    """Листы преподавателей, аудиторий и экзаменов имеют другую структуру. Для поиска пар групп они не нужны."""
    book = sheets(
        ("расписание преподавателей 01.-05.09", False),
        ("расписание аудиторий с 08-13.12", False),
        ("Расписание экзаменов", False),
        ("индивидуальные графики", False),
        ("расписание групп 01.-05.09", False),
    )

    assert titles(candidates(book, DAY)) == ["расписание групп 01.-05.09"]


def test_calendar_plan_stays_a_candidate():
    """Слово «график» встречается и в названиях недельных листов. Календарь отсеивается при разборе."""
    book = sheets(("Календарный график 2026-2027г.", False))

    assert titles(candidates(book, DAY)) == ["Календарный график 2026-2027г."]


def test_closest_by_numbers_goes_first():
    """Неточные даты в названии задают порядок поиска, но не исключают лист из выборки."""
    book = sheets(
        ("расписание групп 01.-05.09", False),
        ("расписание групп 13-18.09", False),
        ("расписание групп 22-27.09", False),
    )

    assert titles(candidates(book, DAY))[0] == "расписание групп 13-18.09"


def test_name_without_numbers_is_tried_last_but_is_tried():
    """Лист без дат в названии тоже может содержать новое расписание."""
    book = sheets(
        ("расписание групп", False),
        ("расписание групп 13-18.09", False),
    )
    picked = titles(candidates(book, DAY))

    assert picked[-1] == "расписание групп"
    assert len(picked) == 2
