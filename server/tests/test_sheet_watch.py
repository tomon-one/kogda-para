"""Слежка за книгой: узнать о новом листе в тот же час, а не следующим утром.

Переход между листами — самое опасное место службы: неделю выкладывают в
пятницу, а утренний поиск нашёл бы её в субботу в 06:00. Поэтому книга
проверяется между делом — одним запросом, и только если в ней появилось
незнакомое имя, запускается настоящий поиск.
"""

import datetime as dt
import json
import os
from types import SimpleNamespace

import httpx
import pytest

from whensclass.parser.native import ParserUnavailable
from whensclass.service import clock, sheet_watch
from whensclass.service.clock import _zone
from whensclass.service.refresher import Refresher
from whensclass.service.sheet_watch import refresh_slot
from whensclass.sources import gsheets, sheet_index
from whensclass.sources.gsheets import SheetInfo
from whensclass.storage.snapshot_store import SnapshotStore


class FakeStore:
    snapshot = None


def watcher(tmp_path, monkeypatch, key="ключ"):
    monkeypatch.setattr(sheet_index.settings, "sheets_api_key", key)
    refresher = Refresher(FakeStore(), tmp_path)
    monkeypatch.setattr(
        "whensclass.service.refresher.settings.sheets_api_key", key, raising=False
    )
    calls = []
    monkeypatch.setattr(
        refresher, "refresh", lambda force=False: calls.append(force) or True
    )
    return refresher, calls


def book(monkeypatch, *titles):
    sheets = [
        SheetInfo(title=title, gid=str(number), hidden=False)
        for number, title in enumerate(titles, 1)
    ]
    monkeypatch.setattr(sheet_index, "list_sheets", lambda: sheets)


def test_first_look_only_remembers(tmp_path, monkeypatch):
    """Первый заход после запуска ничего не запускает: сравнивать не с чем."""
    refresher, calls = watcher(tmp_path, monkeypatch)
    book(monkeypatch, "расписание групп 01.-05.09")

    assert refresher.look_for_new_sheet() is False
    assert calls == []


def test_new_sheet_survives_interrupted_search(tmp_path, monkeypatch):
    job, _ = watcher(tmp_path, monkeypatch)
    old, new = "Расписание групп 11.-16.01", "Расписание групп 18.-23.01"
    book(monkeypatch, old)
    job.look_for_new_sheet()
    book(monkeypatch, old, new)

    def interrupted(force=False):
        assert force
        raise InterruptedError()

    monkeypatch.setattr(job, "refresh", interrupted)
    with pytest.raises(InterruptedError):
        job.look_for_new_sheet()
    restarted, calls = watcher(tmp_path, monkeypatch)
    restarted.look_for_new_sheet()
    assert calls == [True]


def test_watch_recovers_after_storage_error_and_skips_identical_writes(tmp_path, monkeypatch):
    seen = tmp_path / "seen_titles.json"
    seen.mkdir()
    job, calls = watcher(tmp_path, monkeypatch)
    book(monkeypatch, "График 1")
    job.look_for_new_sheet()
    seen.rmdir()
    book(monkeypatch, "График 1", "График 2")
    job.look_for_new_sheet()
    assert calls == [True]
    with seen.open() as previous:
        job.look_for_new_sheet()
        assert seen.stat().st_ino == os.fstat(previous.fileno()).st_ino
    assert json.loads(seen.read_text()) == ["График 1", "График 2"]


def test_invalid_watch_memory_is_rebuilt(tmp_path, monkeypatch):
    seen = tmp_path / "seen_titles.json"
    seen.write_text('[{}]')
    title = "Расписание групп"
    (tmp_path / "retry_titles.json").write_text(json.dumps({
        title: 5, "a": True, "b": -1, "c": 2**65, "d": "4",
    }))
    refresher, calls = watcher(tmp_path, monkeypatch)
    book(monkeypatch, title)
    refresher.look_for_new_sheet()
    assert json.loads((tmp_path / "retry_titles.json").read_text()) == {title: 5}
    assert calls == [] and json.loads(seen.read_text()) == [title]
    refresher.look_for_new_sheet()
    assert calls == [True]


def test_plan_failure_keeps_snapshot_and_recovers(tmp_path, monkeypatch, sheet, sent):
    refresher = Refresher(SnapshotStore(tmp_path), tmp_path)
    now = dt.datetime(2026, 9, 8, 8, 40, tzinfo=_zone())
    assert refresher.refresh(today=now.date())
    snapshot = refresher.store.snapshot

    def unavailable(*_):
        raise ParserUnavailable()

    sheet_watch._daily.cache_clear()
    with monkeypatch.context() as patch:
        patch.setattr(sheet_watch, "parse_auxiliary", unavailable)
        refresher.poll(now)
    assert refresher.store.snapshot is snapshot
    assert json.loads((tmp_path / "refresh-status.json").read_text())["status"] == "stale"
    refresher.poll(now + dt.timedelta(minutes=10))
    assert refresher.status == "ok"


def test_unchanged_book_costs_one_request(tmp_path, monkeypatch):
    """Книга та же — поиск не трогаем. Иначе он шёл бы каждые полчаса."""
    refresher, calls = watcher(tmp_path, monkeypatch)
    book(monkeypatch, "расписание групп 01.-05.09")
    refresher.look_for_new_sheet()

    assert refresher.look_for_new_sheet() is False
    assert calls == []


def test_new_sheet_starts_the_search(tmp_path, monkeypatch):
    """Появилось незнакомое имя — вот ради этого всё и заведено."""
    refresher, calls = watcher(tmp_path, monkeypatch)
    book(monkeypatch, "расписание групп 01.-05.09")
    refresher.look_for_new_sheet()

    book(monkeypatch, "расписание групп 01.-05.09", "расписание групп 14.-19.09")

    assert refresher.look_for_new_sheet() is True
    assert calls == [True], "искать надо принудительно, иначе возьмём лист из памяти"


def test_new_sheet_starts_the_search_once(tmp_path, monkeypatch):
    """Найденный лист перестаёт быть новостью сразу, а не после разбора.

    Разбор может его и отвергнуть — календарный график, например. Если бы
    новизна снималась только удачным разбором, служба искала бы заново каждые
    полчаса до скончания века.
    """
    refresher, calls = watcher(tmp_path, monkeypatch)
    book(monkeypatch, "расписание групп 01.-05.09")
    refresher.look_for_new_sheet()
    book(monkeypatch, "расписание групп 01.-05.09", "Календарный график 2026-2027г.")
    refresher.look_for_new_sheet()

    assert refresher.look_for_new_sheet() is False
    assert calls == [True]


def test_unreachable_book_is_not_a_failure(tmp_path, monkeypatch):
    """Не дозвонились — молчим: утренний поиск никуда не делся."""
    refresher, calls = watcher(tmp_path, monkeypatch)

    def explode():
        raise ConnectionError("подстроено тестом")

    monkeypatch.setattr(sheet_index, "list_sheets", explode)

    assert refresher.look_for_new_sheet() is False
    assert calls == []


def test_full_day_with_seven_lessons(tmp_path, monkeypatch):
    """Совпавшие причины дают один запрос CSV. В полночь служба засыпает."""
    refresher = Refresher(FakeStore(), tmp_path)
    day = dt.datetime(2027, 1, 11, tzinfo=_zone())
    starts = ["08:20", "10:00", "11:50", "13:30", "15:20", "17:00", "18:40"]
    grid = {str(n): [time, ""] for n, time in enumerate(starts, 1)}
    refresher.store.snapshot = SimpleNamespace(bells={day.date(): grid})
    calls, searches = [], []
    book(monkeypatch, "расписание групп")

    def refresh(today, force):
        assert today == day.date()
        calls.append(now.strftime("%H:%M"))
        if force:
            searches.append(now.hour)
        refresher.checked_at = now

    monkeypatch.setattr(refresher, "refresh", refresh)
    for minute in range(24 * 60):
        now = day + dt.timedelta(minutes=minute)
        refresher.poll(now)
    expected = {f"{h:02}:{m:02}" for h in range(6, 24) for m in (0, 20, 40)}
    for start in starts:
        bell = dt.datetime.strptime(start, "%H:%M")
        for offset in (-20, -10, -5, 0, 5, 10):
            expected.add((bell + dt.timedelta(minutes=offset)).strftime("%H:%M"))
    assert calls == sorted(expected)
    assert {"11:30", "13:10", "18:35", "18:45"} <= set(calls)
    assert searches == [6]


def test_busy_check_and_unchanged_sheet_skip_parsing(tmp_path, monkeypatch, sheet):
    refresher = Refresher(SnapshotStore(tmp_path), tmp_path)
    now = dt.datetime(2026, 9, 8, 8, 40, tzinfo=_zone())
    with refresh_slot(tmp_path) as acquired:
        assert acquired
        refresher.poll(now)
        assert refresher.checked_at is None
    refresher.poll(now)
    first = refresher.store.snapshot
    checked = refresher.checked_at
    assert first is not None
    monkeypatch.setattr(refresher, "_parse", lambda *_: pytest.fail("повторный разбор"))
    refresher.poll(now + dt.timedelta(minutes=10))
    assert refresher.checked_at > checked
    assert refresher.store.snapshot is first


def test_new_sheet_and_regular_check_share_even_a_failed_attempt(tmp_path, monkeypatch):
    refresher, calls = watcher(tmp_path, monkeypatch)
    now = dt.datetime(2027, 1, 11, 10, tzinfo=_zone())
    book(monkeypatch, "расписание групп 11.-16.01")
    (tmp_path / "seen_titles.json").write_text("[]")
    monkeypatch.setattr(refresher, "refresh", lambda force: calls.append(force) or False)
    refresher.poll(now)
    assert calls == [True]


def test_transient_failure_retries_once_and_keeps_deep_search(tmp_path, monkeypatch, sheet):
    refresher = Refresher(SnapshotStore(tmp_path), tmp_path)
    now = dt.datetime(2026, 9, 8, 6, tzinfo=_zone())
    calls = []
    book(monkeypatch, "расписание групп")
    clock = SimpleNamespace(monotonic=lambda: elapsed)
    monkeypatch.setattr("whensclass.service.sheet_watch.time", clock)
    elapsed = 0

    def offline(*args, deep, downloaded):
        nonlocal elapsed
        calls.append(deep)
        elapsed += 61
        raise httpx.ReadTimeout("обрыв")

    monkeypatch.setattr(sheet_index, "resolve_window", offline)
    for minute in range(20):
        refresher.poll(now + dt.timedelta(minutes=minute))
        assert calls == ([True] if minute < 3 else [True, True])


def test_earlier_regular_check_replaces_retry(tmp_path, monkeypatch, sheet):
    refresher = Refresher(SnapshotStore(tmp_path), tmp_path)
    start = dt.datetime(2026, 9, 8, 7, 19, tzinfo=_zone())
    fetch = gsheets.fetch_sheet_csv
    calls = []

    def download(**kwargs):
        calls.append(now.minute)
        if len(calls) == 1:
            raise httpx.ReadTimeout("обрыв")
        return fetch(**kwargs)

    monkeypatch.setattr(gsheets, "fetch_sheet_csv", download)
    for minute in range(5):
        now = start + dt.timedelta(minutes=minute)
        refresher.poll(now)
    assert calls == [19, 20]
    assert refresher.status == "ok"


def test_watch_timeout_retries_only_the_book_once(tmp_path, monkeypatch):
    refresher, calls = watcher(tmp_path, monkeypatch)
    start = dt.datetime(2027, 1, 11, 7, 30, tzinfo=_zone())
    refresher.checked_at = start - dt.timedelta(minutes=10)
    searches = []

    def offline():
        searches.append(minute)
        raise httpx.ReadTimeout("обрыв")

    monkeypatch.setattr(sheet_index, "list_sheets", offline)
    for minute in range(6):
        refresher.poll(start + dt.timedelta(minutes=minute))
    assert searches == [0, 2]
    assert calls == []


def test_stale_list_does_not_replace_seen_titles_and_retry_finds_new_week(tmp_path, monkeypatch):
    refresher, calls = watcher(tmp_path, monkeypatch)
    start = dt.datetime(2027, 1, 11, 7, 30, tzinfo=_zone())
    refresher.checked_at = start - dt.timedelta(minutes=10)
    old, new = "Расписание групп 11.-16.01", "Расписание групп 18.-23.01"
    seen = tmp_path / "seen_titles.json"
    seen.write_text(json.dumps([old]))
    monkeypatch.setattr(sheet_index, "_last_list", [SheetInfo("Расписание групп 04.-09.01", "0")])
    monkeypatch.setattr(sheet_index, "_last_list_at", dt.datetime.now(dt.UTC))
    searches = []

    def book_request(key):
        searches.append(minute)
        if not minute:
            raise httpx.ReadTimeout("обрыв")
        return [SheetInfo(old, "1"), SheetInfo(new, "2")]

    monkeypatch.setattr(gsheets, "list_sheets_via_api", book_request)
    for minute in range(5):
        refresher.poll(start + dt.timedelta(minutes=minute))
        if minute < 2:
            assert set(json.loads(seen.read_text())) == {old} and not calls
    assert searches == [0, 2]
    assert calls == [True] and set(json.loads(seen.read_text())) == {old, new}


def test_failed_book_request_is_shared_by_search_and_schedule(tmp_path, monkeypatch, sent):
    refresher = Refresher(SnapshotStore(tmp_path), tmp_path)
    start = dt.datetime(2027, 1, 11, 6, tzinfo=_zone())
    monkeypatch.setattr(sheet_index.settings, "sheets_api_key", "ключ")
    monkeypatch.setattr(sheet_index.settings, "sheet_gid", None)
    monkeypatch.setattr(sheet_index, "_last_list", [])
    attempts = []

    def unavailable(key):
        attempts.append(minute)
        raise httpx.ConnectError("сеть недоступна")

    monkeypatch.setattr(gsheets, "list_sheets_via_api", unavailable)
    for minute in range(6):
        refresher.poll(start + dt.timedelta(minutes=minute))
    assert attempts == [0, 2]


def test_network_retry_waits_for_lock_and_does_not_repeat_in_same_minute(tmp_path, monkeypatch, sheet):
    refresher = Refresher(SnapshotStore(tmp_path), tmp_path)
    start = dt.datetime(2027, 1, 11, 7, 20, tzinfo=_zone())
    calls = []

    def offline(**kwargs):
        calls.append(minute)
        raise httpx.ReadTimeout("обрыв")

    monkeypatch.setattr(gsheets, "fetch_sheet_csv", offline)
    for minute in (0, 0, 1, 2, 3, 4, 5):
        now = start + dt.timedelta(minutes=minute)
        if minute == 2:
            with refresh_slot(tmp_path):
                refresher.poll(now)
        else:
            refresher.poll(now)
    assert calls == [0, 3]


def test_rate_limit_blocks_downloads_until_pause_expires(tmp_path, monkeypatch, google):
    refresher = Refresher(SnapshotStore(tmp_path), tmp_path)
    start = dt.datetime(2026, 9, 8, 8, 20, tzinfo=_zone())
    calls = []

    def limited(request):
        calls.append(now.minute)
        return httpx.Response(429)

    monkeypatch.setattr(sheet_index, "resolve_window", lambda *a, **k: [("лист", "1")])
    google.reply = limited
    monkeypatch.setattr(gsheets, "time", SimpleNamespace(monotonic=lambda: minute * 60, time_ns=gsheets.time.time_ns))
    for minute in range(31):
        if minute == 30:
            # Время загрузчика в отдельном процессе. Сдвигаем срок на диске вместе с часами службы.
            pause = tmp_path / "sheets-pause.json"
            pause.write_text(str(int(pause.read_text()) - 1_800_000))
        now = start + dt.timedelta(minutes=minute)
        refresher.poll(now)
        if minute == 0:
            with pytest.raises(httpx.TransportError):
                gsheets.fetch_sheet_csv("2")
    assert calls == [20, 50]


def test_book_search_and_parse_share_one_budget(tmp_path, monkeypatch, sheet):
    now = dt.datetime(2026, 9, 8, 6, tzinfo=_zone())
    refresher = Refresher(SnapshotStore(tmp_path), tmp_path)
    assert refresher.refresh(today=now.date())
    before = refresher.store.read_view(True)
    elapsed = 0
    monkeypatch.setattr(clock, "monotonic", lambda: elapsed)
    monkeypatch.setattr("whensclass.service.sheet_watch.time", SimpleNamespace(monotonic=lambda: elapsed))

    def search():
        nonlocal elapsed
        elapsed += 100

    parse = refresher._parse
    budgets = []

    def slow(*args):
        nonlocal elapsed
        budgets.append(clock.remaining())
        elapsed += 21
        return parse(*args)

    monkeypatch.setattr(refresher, "_look", search)
    monkeypatch.setattr(refresher, "_parse", slow)
    refresher.poll(now)
    assert budgets == [20]
    assert refresher.failing_since and refresher.store.read_view(True) == before
    assert not (tmp_path / "refresh.running").exists()
    refresher.poll(now + dt.timedelta(minutes=3))
    assert budgets == [20]
    refresher.poll(now + dt.timedelta(minutes=4))
    assert budgets == [20, 120]
    assert refresher.failing_since is None and refresher.store.snapshot is not before[0]


def test_timeout_at_start_does_not_repeat_before_the_retry(tmp_path, monkeypatch, sheet, sent):
    start = dt.datetime(2027, 1, 11, 6, tzinfo=_zone())
    job = Refresher(SnapshotStore(tmp_path), tmp_path)
    elapsed = 0
    calls = []
    monkeypatch.setattr(clock, "monotonic", lambda: elapsed)
    monkeypatch.setattr(sheet_watch, "time", SimpleNamespace(monotonic=lambda: elapsed))

    def book_timeout():
        nonlocal elapsed
        if elapsed:
            return []
        elapsed += clock.REFRESH_SECONDS
        raise clock.RefreshTimeout("просрочен запрос списка")

    def resolve(*args, deep, **kwargs):
        calls.append((minute, deep))
        raise httpx.ReadTimeout("обрыв")

    monkeypatch.setattr(sheet_index, "list_sheets", book_timeout)
    monkeypatch.setattr(sheet_index, "resolve_window", resolve)
    for minute in [0, 3, 4, 5, 6, 7]:
        job.poll(start + dt.timedelta(minutes=minute))
    assert calls == [(4, True)]


def test_closed_sheet_waits_for_regular_check(tmp_path, monkeypatch, sheet, sent):
    refresher = Refresher(SnapshotStore(tmp_path), tmp_path)
    start = dt.datetime(2026, 9, 8, 7, 20, tzinfo=_zone())
    calls = []

    def closed(**kwargs):
        calls.append(now.minute)
        raise gsheets.SheetClosed("требуется вход")

    monkeypatch.setattr(gsheets, "fetch_sheet_csv", closed)
    for minute in range(21):
        now = start + dt.timedelta(minutes=minute)
        refresher.poll(now)
    assert calls == [20, 40]
