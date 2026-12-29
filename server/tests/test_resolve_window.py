"""Набор листов на окно дней: сколько их нужно и когда лезть за ними в сеть.

`resolve_window` решает две вещи разом — правильность (попадут ли в ответ дни
следующей недели) и нагрузку (deep=True это выгрузка книги, без ключа Sheets API
на два десятка мегабайт).

Главная ловушка: соседний лист нельзя спрашивать как `covering(covered_to + 1)`
— день сразу после текущего листа всегда воскресенье, которого нет ни в одном
листе.
"""

import datetime as dt
import time
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from test_sheet_lookup import groups_csv, serve_csv, setup_lookup, visible

from whensclass.service import clock
from whensclass.sources import gsheets, sheet_memory
from whensclass.sources import sheet_index as si

# Лист колледжа живёт с понедельника по субботу через неделю; воскресенье
# между листами не покрыто ничем, и это норма, а не поломка.
CURRENT = ("расписание групп 01.-05.09", "2026-09-02", "2026-09-12")
NEXT = ("расписание групп 14.-19.09", "2026-09-14", "2026-09-26")

MONDAY = dt.date(2026, 9, 7)


@pytest.fixture
def index(tmp_path):
    def build(*ranges):
        memory = sheet_memory.SheetIndex(tmp_path)
        for title, first, last in ranges:
            memory.remember(
                title, None, dt.date.fromisoformat(first), dt.date.fromisoformat(last)
            )
        return memory

    return build


@pytest.fixture(autouse=True)
def no_book(monkeypatch):
    monkeypatch.setattr(si, "list_sheets", lambda: pytest.fail("лишний запрос списка вкладок"))


def titles(window):
    return [title for title, _ in window]


def test_window_inside_one_sheet_takes_one(tmp_path, index):
    """Неделя целиком внутри листа — второй не нужен, в сеть не идём."""
    index(("длинный", "2026-09-02", "2026-09-30"))

    assert titles(si.resolve_window(MONDAY, 8, tmp_path)) == ["длинный"]


def test_window_across_new_year_keeps_the_first_week_after_break(tmp_path, index):
    old = ("осень", "2026-12-21", "2026-12-26")
    new = ("весна", "2027-01-11", "2027-01-16")
    index(old, new)
    start = dt.date(2026, 12, 24)
    assert titles(si.resolve_window(start, 18, tmp_path)) == ["осень"]
    assert titles(si.resolve_window(start, 19, tmp_path)) == ["осень", "весна"]


def test_window_across_the_edge_takes_the_next_from_memory(tmp_path, index):
    """Окно перешагивает границу, следующий лист известен — берём оба.

    Без сети: `deep=False`. Между листами воскресенье, и `covering` на нём
    ответил бы «не знаю».
    """
    index(CURRENT, NEXT)

    window = si.resolve_window(MONDAY, 8, tmp_path)

    assert titles(window) == [CURRENT[0], NEXT[0]]


def test_all_known_sheets_through_the_requested_edge(tmp_path, index):
    first = ("первый", "2026-09-07", "2026-09-08")
    second = ("второй", "2026-09-09", "2026-09-10")
    third = ("третий", "2026-09-11", "2026-09-14")
    later = ("за окном", "2026-09-15", "2026-09-26")
    index(first, second, third, later)
    assert titles(si.resolve_window(MONDAY, 8, tmp_path)) == ["первый", "второй", "третий"]


def test_deep_window_uses_overlapping_sheet_without_requesting_book(tmp_path, index):
    first = ("Первая", "2026-09-07", "2026-09-09")
    second = ("Вторая", "2026-09-09", "2026-09-19")
    index(first, second)
    assert titles(si.resolve_window(MONDAY, 8, tmp_path, deep=True)) == [first[0], second[0]]


def test_unknown_next_sheet_is_not_searched_without_deep(tmp_path, index):
    """Следующего в памяти нет — в сеть без просьбы не лезем.

    Поиск соседнего листа стоит выгрузки книги; раз в сутки не жалко, каждые
    двадцать минут — расточительство.
    """
    index(CURRENT)

    assert titles(si.resolve_window(MONDAY, 8, tmp_path)) == [CURRENT[0]]


def test_deep_search_finds_the_next_sheet(tmp_path, index, monkeypatch, google):
    """А с `deep=True` — ищем и находим."""
    index(CURRENT)
    # Спрашивают про воскресенье 13-го — его нет ни в одном листе, и поиск
    # возвращает ближайший будущий. Это не обход правил, это как он и устроен.
    setup_lookup(monkeypatch, google, visible(CURRENT[0], NEXT[0]), {
        CURRENT[0]: CURRENT[1:], NEXT[0]: NEXT[1:],
    })

    assert titles(si.resolve_window(MONDAY, 8, tmp_path, deep=True)) == [
        CURRENT[0],
        NEXT[0],
    ]


def test_deep_search_that_finds_nothing_keeps_what_it_has(tmp_path, index, monkeypatch, google):
    """Следующий лист ещё не опубликован — отдаём что есть, а не падаем.

    Между листами приложение должно показывать текущую неделю, а не пустоту.
    """
    index(CURRENT)
    setup_lookup(monkeypatch, google, [], {})

    assert titles(si.resolve_window(MONDAY, 8, tmp_path, deep=True)) == [CURRENT[0]]


def test_the_same_sheet_is_not_added_twice(tmp_path, index, monkeypatch, google):
    """Поиск вернул тот же лист — в наборе он остаётся один.

    Иначе снимок склеивался бы сам с собой.
    """
    index(CURRENT)
    setup_lookup(monkeypatch, google, visible(CURRENT[0]), {CURRENT[0]: CURRENT[1:]})

    assert titles(si.resolve_window(MONDAY, 8, tmp_path, deep=True)) == [CURRENT[0]]


def test_manual_override_stops_any_search(tmp_path, index, monkeypatch):
    """Аварийная настройка перебивает всё: ни памяти, ни сети.

    Её ставят руками, когда поиск сломался, а расписание нужно сегодня, —
    и лезть после этого в книгу было бы прямым непослушанием.
    """
    monkeypatch.setattr(si.settings, "sheet_gid", "656498718")
    index(CURRENT, NEXT)

    assert si.resolve_window(MONDAY, 8, tmp_path, deep=True) == [("gid 656498718", "656498718")]


def test_sunday_between_sheets_is_not_a_gap_in_the_window(tmp_path, index):
    """Воскресенье между листами не мешает собрать окно из двух.

    День после конца текущего листа — всегда воскресенье, и спрашивать про
    него бесполезно.
    """
    memory = index(CURRENT, NEXT)
    sunday = dt.date(2026, 9, 13)

    assert memory.covering(sunday) is None, "воскресенья нет ни в одном листе"
    assert memory.following(dt.date.fromisoformat(CURRENT[2])) == (NEXT[0], None)


@pytest.mark.parametrize("status", [200, 429, 503])
def test_search_for_next_week_does_not_download_this_week_twice(google, tmp_path, monkeypatch, status):
    current, following, later = tabs = visible("Расписание групп А", "Расписание групп Б", "График В")
    saturday = MONDAY + dt.timedelta(days=5)
    sheet_memory.SheetIndex(tmp_path).remember(current.title, current.gid, MONDAY, saturday)
    monkeypatch.setattr(si.settings, "min_groups", 3)
    monkeypatch.setattr(si, "list_sheets", lambda: tabs)
    current_text = groups_csv(MONDAY, saturday, saturday)
    week = dt.timedelta(weeks=1)
    next_text = groups_csv(MONDAY + week, saturday + week, saturday + week)

    def fetch(gid):
        if gid == "1":
            return current_text
        if gid == "2":
            return httpx.Response(status, text=next_text)
        return "Не расписание" if status == 200 else httpx.Response(503)

    serve_csv(google, fetch)
    downloaded = {}
    sheets = si.resolve_window(MONDAY, 14, tmp_path, deep=True, downloaded=downloaded)
    selected = [(current.title, "1")]
    if status == 200:
        selected.append((following.title, "2"))
    assert sheets == selected
    fetched = gsheets.fetch_window(sheets, downloaded, {}, retried=False)
    assert [text for text, _ in fetched] == [current_text, next_text][:len(selected)]
    assert gsheets.throttled() == (status == 429)
    expected = ["1", "2"] if status == 429 else ["1", "2", later.gid]
    assert [parse_qs(urlsplit(path).query)["gid"][0] for path, _ in google.requests] == expected


@pytest.mark.parametrize("status", [200, 429, 503])
def test_cold_window_uses_one_book_and_keeps_first_export(tmp_path, google, monkeypatch, status):
    tabs = visible("Расписание групп 07.09", "Расписание групп 14.09")
    current = groups_csv(MONDAY, MONDAY.replace(day=12), MONDAY.replace(day=12))
    following = groups_csv(MONDAY.replace(day=14), MONDAY.replace(day=19), MONDAY.replace(day=19))
    books = []
    monkeypatch.setattr(si, "list_sheets", lambda: books.append(tabs) or tabs)
    monkeypatch.setattr(si.settings, "min_groups", 3)
    serve_csv(google, lambda gid: current if gid == "1" else httpx.Response(status, text=following))

    downloaded = {}
    sheets = si.resolve_window(MONDAY, 14, tmp_path, deep=True, downloaded=downloaded)
    assert books == [tabs]
    assert sheets == [(tab.title, tab.gid) for tab in tabs[:2 if status == 200 else 1]]
    assert downloaded == ({"1": current, "2": following} if status == 200 else {"1": current})
    assert gsheets.throttled() == (status == 429)
    assert [parse_qs(urlsplit(path).query)["gid"][0] for path, _ in google.requests] == ["1", "2"]


@pytest.mark.parametrize("today", [False, True])
def test_second_search_checks_cached_partial_only_for_today(google, tmp_path, monkeypatch, today):
    day = MONDAY + dt.timedelta(days=1)
    sheet, = visible("Расписание групп А")
    text = groups_csv(MONDAY, day, MONDAY, partial=1)
    monkeypatch.setattr(si, "_today", lambda: day if today else MONDAY)
    monkeypatch.setattr(si, "list_sheets", lambda: [sheet])
    monkeypatch.setattr(si.settings, "min_groups", 3)
    serve_csv(google, lambda gid: text)
    downloaded = {}
    assert si.resolve_window(MONDAY, 2, tmp_path, deep=True, downloaded=downloaded) == [(sheet.title, "1")]
    assert downloaded == {"1": text}
    assert len(google.requests) == 1
    expected = (sheet.title, "1") if today else None
    assert sheet_memory.SheetIndex(tmp_path).covering(day) == expected


def test_missing_today_triggers_new_search_and_replaces_snapshot(tmp_path, google, monkeypatch, sent):
    from whensclass.parser.csv_schedule import FIXTURE
    from whensclass.service import refresher
    from whensclass.storage.snapshot_store import SnapshotStore

    today = MONDAY.replace(day=9)
    last = MONDAY.replace(day=12)
    old, new = visible("Расписание групп 07.09", "Расписание групп 09.09")
    index = sheet_memory.SheetIndex(tmp_path)
    index.remember(old.title, old.gid, MONDAY, last)
    replies = {"1": groups_csv(MONDAY, last, last)}
    serve_csv(google, replies.get)
    monkeypatch.setattr(si, "list_sheets", lambda: [old, new])
    monkeypatch.setattr(si, "_today", lambda: today)
    monkeypatch.setattr(si.settings, "window_days", 4)
    monkeypatch.setattr(si.settings, "min_groups", 3)
    monkeypatch.setattr(refresher, "_limits", lambda: FIXTURE)
    monkeypatch.setattr(refresher, "teacher_evidence", lambda day: lambda when: [])
    store = SnapshotStore(tmp_path)
    job = refresher.Refresher(store, tmp_path)
    assert job.refresh(today=today)
    assert store.snapshot.places[today].gid == old.gid

    replies["1"] = groups_csv(MONDAY, today - dt.timedelta(days=1), today)
    replies["2"] = groups_csv(today, last, last)
    assert job.refresh(today=today)
    assert [parse_qs(urlsplit(path).query)["gid"][0] for path, _ in google.requests] == ["1", "1", "1", "2"]
    assert store.snapshot.places[MONDAY].gid == old.gid
    assert store.snapshot.places[today].gid == new.gid
    restored = SnapshotStore(tmp_path)
    assert restored.load() and restored.read_view(True) == store.read_view(True)


def test_search_stops_at_shared_deadline(google, tmp_path, monkeypatch):
    tabs = visible("Расписание групп А", "Расписание групп Б", "График В")
    monkeypatch.setattr(si, "list_sheets", lambda: tabs)
    monkeypatch.setattr(clock, "REFRESH_SECONDS", 0.55)

    def slow(gid):
        time.sleep(0.35)
        return ""

    serve_csv(google, slow)
    with clock.refresh_budget(), pytest.raises(clock.RefreshTimeout):
        si.resolve_for(MONDAY, tmp_path)
    assert len(google.requests) == 2
    assert not sheet_memory._recent_miss(tmp_path, MONDAY)
