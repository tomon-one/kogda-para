"""Поиск листа: день, не покрытый ни одним листом.

Воскресений в листах колледжа нет, поэтому день между двумя листами не покрыт
ничем — и это не повод уходить в stale.
"""

import datetime as dt
import json

from whensclass.domain.models import SheetPlace
from whensclass.sources import sheet_memory
from whensclass.sources.sheet_memory import SheetIndex


def index_with(tmp_path, *ranges):
    index = SheetIndex(tmp_path)
    for title, first, last in ranges:
        index.remember(title, None, dt.date.fromisoformat(first), dt.date.fromisoformat(last))
    return index


def test_covering_finds_exact_sheet(tmp_path):
    index = index_with(tmp_path, ("первый", "2026-09-02", "2026-09-12"))
    assert index.covering(dt.date(2026, 9, 8)) == ("первый", None)
    assert index.covering(dt.date(2026, 9, 13)) is None


def test_shortened_window_only_corrects_the_sheets_actually_read(tmp_path):
    index = SheetIndex(tmp_path)
    day = dt.date(2026, 9, 15)
    for title, gid in [("первый", "1"), ("второй", "2"), ("замена", "4"), ("нет ответа", "5")]:
        index.remember(title, gid, day.replace(day=1), day.replace(day=26))
    before = index.known
    places = {
        day.replace(day=n): SheetPlace(gid, n)
        for n, gid in [(9, "2"), (8, "2"), (3, "1"), (2, "3"), (4, "5")]
    }
    index.shorten(day, [("первый", "1"), ("второй", "2"), ("замена", "3")], places)
    saved = SheetIndex(tmp_path).known
    assert saved["первый"]["from"] == saved["первый"]["to"] == "2026-09-03"
    assert saved["второй"]["from"] == "2026-09-08"
    assert saved["второй"]["to"] == "2026-09-09"
    assert saved["замена"] == before["замена"]
    assert saved["нет ответа"] == before["нет ответа"]


def test_sunday_between_sheets_takes_the_upcoming_one(tmp_path):
    """13 сентября — воскресенье между листами. Смотреть надо вперёд."""
    index = index_with(
        tmp_path,
        ("прошлый", "2026-09-02", "2026-09-12"),
        ("следующий", "2026-09-14", "2026-09-19"),
    )
    assert index.nearest(dt.date(2026, 9, 13)) == ("следующий", None)


def test_without_next_sheet_falls_back_to_the_last_known(tmp_path):
    """Следующий лист ещё не выложен: прежний лучше пустоты."""
    index = index_with(tmp_path, ("прошлый", "2026-09-02", "2026-09-12"))
    assert index.nearest(dt.date(2026, 9, 13)) == ("прошлый", None)


def test_nearest_returns_covering_sheet_when_there_is_one(tmp_path):
    index = index_with(
        tmp_path,
        ("прошлый", "2026-09-02", "2026-09-12"),
        ("следующий", "2026-09-14", "2026-09-19"),
    )
    assert index.nearest(dt.date(2026, 9, 15)) == ("следующий", None)


def test_empty_index_has_no_fallback(tmp_path):
    assert SheetIndex(tmp_path).nearest(dt.date(2026, 9, 13)) is None


def test_invalid_cache_entry_does_not_hide_the_new_semester(tmp_path):
    day = dt.date(2027, 1, 11)
    (tmp_path / "sheet_index.json").write_text(json.dumps({
        "сломанный": None, "нет даты": {"from": "2027-01-08", "to": "неизвестно"},
        "первый": {"from": "2027-01-11", "to": "2027-01-16", "gid": "1"},
    }))
    index = SheetIndex(tmp_path)
    assert index.covering(day) == ("первый", "1")
    assert index.nearest(day - dt.timedelta(days=1)) == ("первый", "1")


def test_broken_misses_do_not_block_the_book_or_erase_valid_misses(tmp_path):
    path = tmp_path / "sheet_misses.json"
    now = dt.datetime.now(dt.UTC)
    recent = (now - dt.timedelta(minutes=5)).isoformat()
    day = dt.date(2027, 1, 11)
    path.write_text(json.dumps({
        "2027-01-10": recent, "2027-01-11": "2027-01-11T00:00:00", "2027-01-12": "?",
        "2027-01-13": (now + dt.timedelta(days=1)).isoformat(),
        "2027-01-14": (now - dt.timedelta(hours=2)).isoformat(),
    }))
    assert not sheet_memory._recent_miss(tmp_path, day)
    sheet_memory._remember_miss(tmp_path, day)
    assert sheet_memory._recent_miss(tmp_path, day)
    saved = json.loads(path.read_text())
    assert set(saved) == {"2027-01-10", "2027-01-11"}
    assert saved["2027-01-10"] == recent


def test_renamed_sheet_replaces_its_old_name(tmp_path):
    """Тот же gid под новым именем — тот же лист, старое имя забывается."""
    index = SheetIndex(tmp_path)
    index.remember("расписание групп 01.-05.09", "656498718", dt.date(2026, 9, 2), dt.date(2026, 9, 12))
    index.remember("расписание групп 01.-19.09", "656498718", dt.date(2026, 9, 2), dt.date(2026, 9, 19))
    assert list(index.known) == ["расписание групп 01.-19.09"]
    assert index.covering(dt.date(2026, 9, 5)) == ("расписание групп 01.-19.09", "656498718")


def test_sheets_without_gid_are_not_confused_with_each_other(tmp_path):
    """Без gid листы различимы только по имени — ничего не забываем."""
    index = index_with(tmp_path, ("а", "2026-09-02", "2026-09-05"), ("б", "2026-09-07", "2026-09-12"))
    assert set(index.known) == {"а", "б"}

