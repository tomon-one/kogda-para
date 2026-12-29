"""Окно из нескольких листов: следующий лист недописан, отвергнут или ещё
не начался, а текущий исправен — правки текущего доходят до людей.
"""

import datetime as dt
import hashlib
import json
import time
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from test_refresh_failures import TODAY, a_teacher, cell_replace, weeks_later
from test_sheet_lookup import groups_csv

from whensclass.config import settings
from whensclass.parser.csv_schedule import FIXTURE
from whensclass.parser.export import read_csv
from whensclass.service import clock
from whensclass.service import refresher as refresher_mod
from whensclass.service.refresher import Refresher
from whensclass.sources import gsheets, sheet_index
from whensclass.storage.snapshot_store import SnapshotStore, _to_dict


def test_new_window_downloads_selected_sheet_once_per_refresh(tmp_path, monkeypatch, sent, fixture_csv, google):
    title = "расписание групп 01.-19.09"
    conditional = []
    exchange = gsheets._exchange

    def record(url, **params):
        if params.get("if_digest"):
            conditional.append(params["if_digest"])
        return exchange(url, **params)

    text = fixture_csv
    monkeypatch.setattr(settings, "sheet_gid", None)
    monkeypatch.setattr(sheet_index, "list_sheets", lambda: [gsheets.SheetInfo(title, "42")])
    google.reply = lambda request: httpx.Response(200, text=text)
    monkeypatch.setattr(gsheets, "_exchange", record)
    monkeypatch.setattr(sheet_index, "_candidate_limits", lambda: FIXTURE)
    monkeypatch.setattr(refresher_mod, "_limits", lambda: FIXTURE)
    monkeypatch.setattr(refresher_mod, "teacher_evidence", lambda day: lambda when: [])
    store = SnapshotStore(tmp_path)
    refresher = Refresher(store, tmp_path)
    assert refresher.refresh(today=TODAY)
    assert _requests(google) == ["42"]
    assert not conditional
    before = store.snapshot
    text = cell_replace(text, "Математика", "Алгебра")
    assert refresher.refresh(today=TODAY)
    assert _requests(google) == ["42", "42"]
    assert conditional == [hashlib.sha256(fixture_csv.encode()).hexdigest()]
    assert store.snapshot.schedule != before.schedule


def test_published_window_matches_memory_and_survives_restart(tmp_path, sheet, sent):
    store = SnapshotStore(tmp_path)
    assert Refresher(store, tmp_path).refresh(today=TODAY)
    saved = json.loads(store.path.read_bytes())
    assert saved["snapshot"] == json.loads(json.dumps(_to_dict(store.snapshot)))
    restored = SnapshotStore(tmp_path)
    assert restored.load()
    assert restored.read_view(True) == store.read_view(True)


@pytest.mark.parametrize("unavailable_next", [False, True])
def test_missing_gid_reloads_book_and_publishes_new_export(
    tmp_path, monkeypatch, google, sent, fixture_csv, unavailable_next,
):
    title = "Расписание групп 01.-19.09"
    monkeypatch.setattr(settings, "sheet_gid", None)
    monkeypatch.setattr(settings, "sheets_api_key", "test-key")
    monkeypatch.setattr(settings, "window_days", 24 if unavailable_next else 3)
    monkeypatch.setattr(sheet_index, "_candidate_limits", lambda: FIXTURE)
    monkeypatch.setattr(refresher_mod, "_limits", lambda: FIXTURE)
    monkeypatch.setattr(refresher_mod, "teacher_evidence", lambda day: lambda when: [])
    sheet_index.SheetIndex(tmp_path).remember(title, "1", TODAY - dt.timedelta(days=1), TODAY)
    calls = []

    def reply(request):
        gid = parse_qs(urlsplit(request.path).query).get("gid")
        calls.append(gid[0] if gid else "book")
        if not gid:
            sheets = [{"properties": {"title": title, "sheetId": 2}}]
            if unavailable_next:
                sheets.append({"properties": {"title": "Расписание групп 21.09", "sheetId": 3}})
            return httpx.Response(200, json={"sheets": sheets})
        if gid == ["1"]:
            return httpx.Response(404)
        if gid == ["3"]:
            return httpx.Response(503)
        return httpx.Response(200, text=fixture_csv)

    google.reply = reply
    store = SnapshotStore(tmp_path)
    assert Refresher(store, tmp_path).refresh(today=TODAY)
    assert calls == ["1", "book", "2"] + (["3"] if unavailable_next else [])
    assert sheet_index.SheetIndex(tmp_path).covering(TODAY) == (title, "2")
    restored = SnapshotStore(tmp_path)
    assert restored.load() and restored.snapshot.places[TODAY].gid == "2"


@pytest.mark.parametrize(("code", "network_error"), [(400, False), (404, False), (404, True)])
def test_replaced_middle_week_is_not_skipped_before_a_known_later_week(
    tmp_path, monkeypatch, google, sent, code, network_error,
):
    monday = TODAY - dt.timedelta(days=1)
    days = [monday + dt.timedelta(weeks=i) for i in range(3)]
    titles = [f"Расписание групп {day:%d.%m}" for day in days]
    monkeypatch.setattr(settings, "window_days", 15)
    monkeypatch.setattr(settings, "sheet_gid", None)
    monkeypatch.setattr(settings, "min_groups", 3)
    monkeypatch.setattr(settings, "sheets_api_key", "test-key")
    monkeypatch.setattr(refresher_mod, "_limits", lambda: FIXTURE)
    monkeypatch.setattr(refresher_mod, "teacher_evidence", lambda day: lambda when: [])
    index = sheet_index.SheetIndex(tmp_path)
    exports = {}
    for i, (day, title) in enumerate(zip(days, titles, strict=True), 1):
        last = day + dt.timedelta(days=5)
        index.remember(title, str(i), day, last)
        exports[str(i)] = groups_csv(day, last, last)
    exports["4"] = exports.pop("2")
    calls = []

    def reply(request):
        gid = parse_qs(urlsplit(request.path).query).get("gid")
        calls.append(gid[0] if gid else "book")
        if not gid:
            return httpx.Response(200, json={"sheets": [
                {"properties": {"title": title, "sheetId": new_id}}
                for title, new_id in zip(titles, [1, 4, 3], strict=True)
            ]})
        if gid == ["2"]:
            return httpx.Response(code)
        if network_error and gid == ["4"]:
            return httpx.Response(503)
        return httpx.Response(200, text=exports[gid[0]])

    google.reply = reply
    store = SnapshotStore(tmp_path)
    refresher = Refresher(store, tmp_path)
    if network_error:
        assert not refresher.refresh(today=TODAY)
        assert store.snapshot is None and not store.path.exists()
        assert calls.count("book") == 1
        assert sheet_index.SheetIndex(tmp_path).covering(days[1]) == (titles[1], "2")
        calls.clear()
        network_error = False
    assert refresher.refresh(today=TODAY)
    assert calls.count("book") == 1
    assert [store.snapshot.places[d].gid for d in days] == ["1", "4", "3"]
    assert sheet_index.SheetIndex(tmp_path).covering(days[1]) == (titles[1], "4")
    assert calls.count("4") == 1


# --- Недописанный следующий лист -------------------------------------------


def _first_day_only(fixture_csv: str, new_date: str) -> str:
    """Следующий лист, который колледж только начал: шапка и один день."""
    import csv
    import io

    from whensclass.parser.dates import date_rows

    rows = read_csv(fixture_csv)
    starts = sorted(date_rows([r[0] if r else "" for r in rows]).values())
    first, second = starts[0] - 1, starts[1] - 1
    kept = rows[:second]
    kept[first][0] = new_date
    buf = io.StringIO()
    csv.writer(buf, lineterminator="\n").writerows(kept)
    return buf.getvalue()


def _serve(google, texts, titles=("лист", "следующий")):
    def reply(request):
        gid = parse_qs(urlsplit(request.path).query)["gid"][0]
        value = texts[titles[int(gid) - 1]]
        if isinstance(value, httpx.ReadTimeout):
            time.sleep(0.5)
            return None
        if isinstance(value, httpx.HTTPStatusError):
            return value.response
        if isinstance(value, int):
            return httpx.Response(value)
        return httpx.Response(200, content=value.encode())

    google.reply = reply


def _requests(google):
    return [parse_qs(urlsplit(path).query)["gid"][0] for path, _ in google.requests]


def test_window_omits_csv_only_if_every_sheet_matches(google):
    sheets = [("лист", "1"), ("следующий", "2")]
    texts = {"лист": "Первая\r\n", "следующий": "Вторая\n"}
    known = {sheet: hashlib.sha256(texts[sheet[0]].encode()).hexdigest() for sheet in sheets}
    _serve(google, texts)
    texts["лист"] = "\ufeff" + texts["лист"]
    assert gsheets.fetch_window(sheets, {}, known, False) is None
    texts["следующий"] = ""
    result = gsheets.fetch_window(sheets, {}, known, False)
    assert result == [("Первая\r\n", known[sheets[0]]), ("", hashlib.sha256(b"").hexdigest())]
    assert _requests(google) == ["1", "2", "1", "2"]


def test_window_keeps_search_results_and_only_downloads_missing_sheets(google):
    sheets = [("лист", "1"), ("следующий", "2"), ("третий", "3")]
    texts = {"лист": "новая правка", "следующий": "вторая", "третий": "третья"}
    _serve(google, texts, tuple(texts))
    cached = {"1": "первая"}
    result = gsheets.fetch_window(sheets, cached, {}, False)
    assert [text for text, _ in result] == ["первая", "вторая", "третья"]
    assert _requests(google) == ["2", "3"]
    cached["3"] = texts["третий"]
    texts["следующий"] = 429
    for _ in range(2):
        result = gsheets.fetch_window(sheets, cached, {}, False)
        assert result[0][0] == "первая" and result[2][0] == "третья"
        assert isinstance(result[1], httpx.HTTPError)
    assert _requests(google) == ["2", "3", "2"]


def test_window_has_one_deadline_for_all_exports(google, monkeypatch):
    def reply(request):
        time.sleep(0.35)
        return httpx.Response(200, content=b"csv")

    google.reply = reply
    monkeypatch.setattr(clock, "REFRESH_SECONDS", 0.55)
    with clock.refresh_budget(), pytest.raises(clock.RefreshTimeout):
        gsheets.fetch_window([("a", "1"), ("b", "2"), ("c", "3")], {}, {}, False)
    assert _requests(google) == ["1", "2"]


def test_window_stops_at_login_page_and_identifies_the_sheet(google):
    _serve(google, {"лист": "строка", "следующий": "<html>"})
    with pytest.raises(gsheets.SheetClosed, match="gid 2"):
        gsheets.fetch_window([("лист", "1"), ("следующий", "2"), ("третий", "3")], {}, {}, False)
    assert _requests(google) == ["1", "2"]


@pytest.mark.parametrize("code", [400, 404])
def test_dead_middle_gid_stops_window_and_reloads_book_once(
    tmp_path, google, monkeypatch, sent, fixture_csv, code,
):
    calls = []

    def window(*args, deep, **kwargs):
        calls.append(deep)
        if deep:
            return [("лист", "1"), ("следующий", "3")]
        return [("лист", "1"), ("следующий", "2"), ("лишний", "4")]

    _serve(google, {"лист": fixture_csv, "старый": code, "новый": weeks_later(fixture_csv, 2)},
           ("лист", "старый", "новый"))
    monkeypatch.setattr(sheet_index, "resolve_window", window)
    monkeypatch.setattr(refresher_mod, "_limits", lambda: FIXTURE)
    store = SnapshotStore(tmp_path)
    assert Refresher(store, tmp_path).refresh(today=TODAY)
    assert store.snapshot.places[TODAY + dt.timedelta(weeks=2)].gid == "3"
    assert calls == [False, True]
    assert _requests(google) == ["1", "2", "1", "3"]


def test_window_stops_at_quota_and_keeps_received_week(tmp_path, google, monkeypatch, sent, fixture_csv):
    sheets = [("лист", "1"), ("следующий", "2"), ("третий", "3")]
    monkeypatch.setattr(sheet_index, "resolve_window", lambda *a, **k: sheets)
    monkeypatch.setattr(refresher_mod, "_limits", lambda: FIXTURE)
    _serve(google, {"лист": fixture_csv, "следующий": 429})
    store = SnapshotStore(tmp_path)
    refresher = Refresher(store, tmp_path)
    assert refresher.refresh(today=TODAY)
    assert TODAY in store.snapshot.dates and refresher.status == "ok"
    assert gsheets.throttled()
    monkeypatch.setattr(gsheets, "_pause_until", 0.0)
    assert gsheets.throttled()
    assert not refresher.refresh(today=TODAY)
    assert _requests(google) == ["1", "2"]


def test_later_week_does_not_hide_unavailable_today(tmp_path, google, monkeypatch, sent, fixture_csv):
    sheets = [("первый", "1"), ("середина", "2"), ("третий", "3")]
    monkeypatch.setattr(sheet_index, "resolve_window", lambda *a, **k: sheets)
    monkeypatch.setattr(refresher_mod, "_limits", lambda: FIXTURE)
    texts = {"первый": fixture_csv, "середина": weeks_later(fixture_csv, 2), "третий": weeks_later(fixture_csv, 4)}
    _serve(google, texts, tuple(texts))
    today = TODAY + dt.timedelta(weeks=2)
    store = SnapshotStore(tmp_path)
    refresher = Refresher(store, tmp_path)
    assert refresher.refresh(today=today)
    before = store.snapshot
    assert before.places[today].gid == "2"
    texts["середина"] = 503
    assert not refresher.refresh(today=today)
    assert store.snapshot is before
    assert refresher.last_error == "таблица не прочиталась: HTTPStatusError"
    assert refresher._retryable


def test_same_csv_after_failure_updates_replaced_gid(tmp_path, google, monkeypatch, sent, fixture_csv):
    gid = "1"
    monkeypatch.setattr(sheet_index, "resolve_window", lambda *a, **k: [("лист", gid)])
    monkeypatch.setattr(refresher_mod, "_limits", lambda: FIXTURE)
    store = SnapshotStore(tmp_path)
    refresher = Refresher(store, tmp_path)
    google.reply = httpx.Response(200, content=fixture_csv.encode())
    assert refresher.refresh(today=TODAY)
    assert store.snapshot.places[TODAY].gid == "1"
    google.reply = httpx.Response(503)
    assert not refresher.refresh(today=TODAY)
    gid = "2"
    google.reply = httpx.Response(200, content=fixture_csv.encode())
    assert refresher.refresh(today=TODAY)
    assert store.snapshot.places[TODAY].gid == "2"
    assert _requests(google) == ["1", "1", "2"]


def test_half_built_next_sheet_is_left_out_not_fatal(tmp_path, sent, fixture_csv, monkeypatch, google):
    """Колледж завёл следующий лист и вписал в него один день: лист
    пропускается до поры, а не валит весь набор со stale у всех."""
    texts = {
        "лист": fixture_csv,
        "следующий": _first_day_only(fixture_csv, "14.09.2026 понедельник"),
    }
    monkeypatch.setattr(
        sheet_index, "resolve_window", lambda *a, **k: [("лист", "1"), ("следующий", "2")]
    )
    _serve(google, texts)
    monkeypatch.setattr(refresher_mod, "_limits", lambda: FIXTURE)

    store = SnapshotStore(tmp_path)
    r = Refresher(store, tmp_path)
    assert r.refresh(today=TODAY) is True
    assert r.status == "ok" and not sent
    assert max(store.snapshot.dates) < dt.date(2026, 9, 14)
    rejected = list((tmp_path / "history" / "2").glob("*-rejected.txt"))
    assert rejected and "недописан" in rejected[0].read_text("utf-8")

    # Правка сегодняшнего листа доходит, пока следующий недописан.
    name = a_teacher(fixture_csv)
    texts["лист"] = cell_replace(fixture_csv, name, "Смит А. А.")
    assert r.refresh(today=TODAY) is True
    assert "Смит А. А." in store.teachers.names.values()


@pytest.mark.parametrize("error", [
    httpx.ReadTimeout("не дождались ответа"),
    httpx.HTTPStatusError(
        "HTTP 503", request=httpx.Request("GET", "https://example.test"),
        response=httpx.Response(503),
    ),
])
def test_future_fetch_failure_does_not_block_current_changes(tmp_path, sent, fixture_csv, monkeypatch, google, error):
    monkeypatch.setattr(settings, "http_timeout", 0.2)
    texts = {"лист": fixture_csv, "следующий": error}

    monkeypatch.setattr(sheet_index, "resolve_window", lambda *a, **k: [("лист", "1"), ("следующий", "2")])
    _serve(google, texts)
    monkeypatch.setattr(refresher_mod, "_limits", lambda: FIXTURE)
    store = SnapshotStore(tmp_path)
    refresher = Refresher(store, tmp_path)
    assert refresher.refresh(today=TODAY)
    texts["лист"] = cell_replace(fixture_csv, a_teacher(fixture_csv), "Смит А. А.")
    assert refresher.refresh(today=TODAY)
    assert "Смит А. А." in store.teachers.names.values()
    assert refresher.status == "ok"
    assert not refresher.refresh(today=dt.date(2026, 9, 14))
    assert refresher.status == "ok"
    assert refresher.last_error == f"таблица не прочиталась: {type(error).__name__}"


def test_published_future_sheet_survives_timeout_and_restart(tmp_path, sent, fixture_csv, monkeypatch, google):
    future = weeks_later(fixture_csv, 2)
    texts = {"лист": fixture_csv, "следующий": future}

    monkeypatch.setattr(sheet_index, "resolve_window", lambda *a, **k: [("лист", "1"), ("следующий", "2")])
    _serve(google, texts)
    monkeypatch.setattr(refresher_mod, "_limits", lambda: FIXTURE)
    store = SnapshotStore(tmp_path)
    live = Refresher(store, tmp_path)
    assert live.refresh(today=TODAY)
    published = store.snapshot.for_sheet("следующий", "2")
    assert published.total_lessons() > 0
    monkeypatch.setattr(settings, "http_timeout", 0.2)
    texts["следующий"] = httpx.ReadTimeout("таймаут")
    live.refresh(today=TODAY)
    assert store.snapshot.for_sheet("следующий", "2") == published
    texts["лист"] = cell_replace(fixture_csv, a_teacher(fixture_csv), "Смит А. А.")

    restarted = SnapshotStore(tmp_path)
    assert restarted.load()
    refresher = Refresher(restarted, tmp_path)
    assert refresher.refresh(today=TODAY)
    assert "Смит А. А." in restarted.teachers.names.values()
    assert restarted.snapshot.for_sheet("следующий", "2") == published
    assert not refresher.refresh(today=published.dates[0])
    assert refresher.last_error == "таблица не прочиталась: ReadTimeout"
    assert restarted.snapshot.for_sheet("следующий", "2") == published

    texts["следующий"] = future
    assert refresher.refresh(today=published.dates[0])
    assert refresher.last_error is None


def test_next_sheet_with_a_format_error_is_left_out_with_an_alarm(
    tmp_path, sent, fixture_csv, monkeypatch, google
):
    """Черновик следующей вкладки с ошибкой формата (день недели не тот)
    выпадает из окна, а владельцу — тревога. Если без него окну нечем покрыть
    сегодня — это отказ."""
    texts = {
        "лист": fixture_csv,
        "следующий": cell_replace(fixture_csv, "03.09.2026 четверг", "03.09.2026 пятница"),
    }
    monkeypatch.setattr(
        sheet_index, "resolve_window", lambda *a, **k: [("лист", "1"), ("следующий", "2")]
    )
    _serve(google, texts)
    monkeypatch.setattr(refresher_mod, "_limits", lambda: FIXTURE)

    store = SnapshotStore(tmp_path)
    r = Refresher(store, tmp_path)
    assert r.refresh(today=TODAY) is True
    assert r.status == "ok"
    assert len(sent) == 1 and "'следующий'" in sent[0]["message"], sent
    rejected = list((tmp_path / "history" / "2").glob("*-rejected.txt"))
    assert rejected and "пятница" in rejected[0].read_text("utf-8")

    other = SnapshotStore(tmp_path / "позже")
    late = Refresher(other, tmp_path / "позже")
    assert late.refresh(today=dt.date(2026, 9, 14)) is False
    assert "лист 'следующий'" in late.last_error

    # Тот же заход по неизменным листам, когда текущий кончился: короткий
    # путь по хешам не выдаёт окно, не покрывающее сегодня, за ok.
    assert r.refresh(today=dt.date(2026, 9, 14)) is False
    assert r.status == "stale" and "лист 'следующий'" in r.last_error



def test_next_sheet_over_the_size_limit_is_left_out_with_an_alarm(
    tmp_path, sent, fixture_csv, monkeypatch, google
):
    """Следующий лист больше предела: выпадает из окна, как отвергнутый, а не
    роняет весь заход. Текущий принят, владельцу — тревога о следующем."""
    monkeypatch.setattr(gsheets, "MAX_SHEET_CHARS", len(fixture_csv))
    texts = {"лист": fixture_csv, "следующий": fixture_csv + "x"}
    monkeypatch.setattr(
        sheet_index, "resolve_window", lambda *a, **k: [("лист", "1"), ("следующий", "2")]
    )
    _serve(google, texts)
    monkeypatch.setattr(refresher_mod, "_limits", lambda: FIXTURE)

    r = Refresher(SnapshotStore(tmp_path), tmp_path)
    assert r.refresh(today=TODAY) is True
    assert r.status == "ok"
    assert len(sent) == 1 and "'следующий'" in sent[0]["message"], sent


def test_week_moved_to_a_new_sheet_is_found_in_the_same_refresh(
    tmp_path, sent, fixture_csv, monkeypatch, google
):
    """Колледж вынес текущую неделю в новый лист и стёр её из прежнего, а память
    поиска помнит прежний длиннее. Сегодня пропало — служба забывает память про
    листы окна и в том же заходе ищет заново, а не стоит в stale до воскресенья."""
    import csv
    import io

    from whensclass.parser.dates import date_rows

    rows = read_csv(fixture_csv)
    starts = sorted(date_rows([r[0] if r else "" for r in rows]).values())
    head, cut = rows[:starts[0] - 1], starts[4] - 1  # 07.09 — понедельник второй недели

    def text(part):
        buf = io.StringIO()
        csv.writer(buf, lineterminator="\n").writerows(part)
        return buf.getvalue()

    texts = {"лист": fixture_csv}
    deep = []

    def window(*args, deep=False, **kwargs):
        if deep and "новый" in texts:
            return [("лист", "1"), ("новый", "2")]
        return [("лист", "1")]

    monkeypatch.setattr(sheet_index, "resolve_window", lambda *a, **k: (deep.append(k.get("deep")), window(*a, **k))[1])
    _serve(google, texts, ("лист", "новый"))
    monkeypatch.setattr(refresher_mod, "_limits", lambda: FIXTURE)

    store = SnapshotStore(tmp_path)
    r = Refresher(store, tmp_path)
    assert r.refresh(today=TODAY) is True
    texts.update({"лист": text(rows[:cut]), "новый": text(head + rows[cut:])})
    assert r.refresh(today=TODAY) is True
    assert r.status == "ok" and TODAY in store.snapshot.dates
    assert deep == [False, True]
    assert _requests(google) == ["1", "1", "1", "2"]


def test_unfilled_sheet_after_a_break_is_not_a_failure(tmp_path, sent, fixture_csv, monkeypatch):
    """Каникулы: старый лист кончился, колледж заводит следующий и дописывает
    группу за группой. Недописанный лист, который начнётся позже сегодня, —
    единственный в окне: это прежний снимок при ok, а не stale у всех."""
    from whensclass.parser.csv_schedule import Limits

    texts = {"старый": fixture_csv, "новый": weeks_later(fixture_csv, 3)}
    window = [[("старый", "1")]]
    monkeypatch.setattr(sheet_index, "resolve_window", lambda *a, **k: window[0])
    monkeypatch.setattr(gsheets, "fetch_sheet_csv", lambda gid=None, title=None: texts[title])
    limits = [FIXTURE]
    monkeypatch.setattr(refresher_mod, "_limits", lambda: limits[0])

    store = SnapshotStore(tmp_path)
    r = Refresher(store, tmp_path)
    assert r.refresh(today=TODAY) is True
    before = store.snapshot
    window[0] = [("новый", "2")]
    limits[0] = Limits(FIXTURE.min_groups, FIXTURE.min_dates, 10**6)
    monday = dt.date(2026, 9, 14)
    assert r.refresh(today=monday, force=True) is False
    assert r.status == "ok" and store.snapshot is before and not sent
    assert list((tmp_path / "history" / "2").glob("*-rejected.txt"))

    # Колледж дописал — лист принят.
    limits[0] = FIXTURE
    assert r.refresh(today=monday, force=True) is True
    assert min(store.snapshot.dates) == dt.date(2026, 9, 23)

    # Недописан лист, который уже идёт, — отказ.
    limits[0] = Limits(FIXTURE.min_groups, FIXTURE.min_dates, 10**6)
    assert r.refresh(today=dt.date(2026, 9, 24), force=True) is False
    assert r.status == "stale"


def test_too_small_current_sheet_still_fails_and_names_itself(
    tmp_path, sheet, sent, fixture_csv
):
    """Мал сам сегодняшний лист — это отказ, и err называет лист."""
    store = SnapshotStore(tmp_path)
    r = Refresher(store, tmp_path)
    sheet["text"] = _first_day_only(fixture_csv, "08.09.2026 вторник")
    assert r.refresh(today=TODAY) is False
    assert r.status in ("stale", "empty") and "лист 'лист'" in r.last_error


def test_window_of_sheets_starts_on_monday_like_the_app(tmp_path, sheet, sent, monkeypatch):
    """Набор листов — с понедельника, как окно приложения: иначе в воскресенье
    на стыке листов в снимке останется только будущий лист."""
    asked = []

    def window(start, days, state_dir, deep=False, *, downloaded=None):
        asked.append((start, days))
        return [("лист", "656498718")]

    monkeypatch.setattr(sheet_index, "resolve_window", window)
    r = Refresher(SnapshotStore(tmp_path), tmp_path)
    r.refresh(today=dt.date(2026, 9, 13))  # воскресенье
    assert asked[0] == (dt.date(2026, 9, 7), settings.window_days + 6)


def test_only_the_failing_sheet_is_archived_as_rejected(
    tmp_path, sent, fixture_csv, monkeypatch, google
):
    """Отвергнутым в архив ложится только упавший лист: исправный текущий не
    получает чужое «нашёл всего». Отвергнутый следующий выпадает из окна,
    отвергнутый текущий — отказ всего захода."""
    broken = fixture_csv.replace("Дисциплина", "Предмет")
    texts = {"лист": fixture_csv, "следующий": broken}
    monkeypatch.setattr(
        sheet_index, "resolve_window", lambda *a, **k: [("лист", "1"), ("следующий", "2")]
    )
    _serve(google, texts)
    monkeypatch.setattr(refresher_mod, "_limits", lambda: FIXTURE)
    r = Refresher(SnapshotStore(tmp_path / "а"), tmp_path / "а")
    assert r.refresh(today=TODAY) is True
    assert not list((tmp_path / "а" / "history" / "1").glob("*-rejected*"))
    assert list((tmp_path / "а" / "history" / "2").glob("*-rejected.txt"))

    texts.update({"лист": broken, "следующий": fixture_csv})
    r = Refresher(SnapshotStore(tmp_path / "б"), tmp_path / "б")
    assert r.refresh(today=TODAY) is False
    assert list((tmp_path / "б" / "history" / "1").glob("*-rejected.txt"))
    assert not list((tmp_path / "б" / "history" / "2").glob("*-rejected*"))


def test_one_changed_sheet_of_two_rebuilds_the_whole_window(
    tmp_path, sent, fixture_csv, monkeypatch, google
):
    """Окно из двух листов, изменился один —
    снимок пересобирается из обоих."""
    later = fixture_csv
    for old, new in (("02.09.2026", "14.09.2026"), ("03.09.2026", "15.09.2026"),
                     ("04.09.2026", "16.09.2026"), ("05.09.2026", "17.09.2026"),
                     ("07.09.2026", "18.09.2026"), ("08.09.2026", "19.09.2026"),
                     ("09.09.2026", "21.09.2026"), ("10.09.2026", "22.09.2026"),
                     ("11.09.2026", "23.09.2026"), ("12.09.2026", "24.09.2026")):
        later = later.replace(old, new)
    import re as _re

    later = _re.sub(r"(\d\d\.09\.2026)\s+\w+", r"\1", later)
    texts = {"лист": fixture_csv, "следующий": later}
    monkeypatch.setattr(
        sheet_index, "resolve_window", lambda *a, **k: [("лист", "1"), ("следующий", "2")]
    )
    _serve(google, texts)
    monkeypatch.setattr(refresher_mod, "_limits", lambda: FIXTURE)
    store = SnapshotStore(tmp_path)
    r = Refresher(store, tmp_path)
    assert r.refresh(today=TODAY) is True
    before = store.snapshot
    assert r.refresh(today=TODAY) is False
    assert r.status == "ok" and store.snapshot is before
    assert _requests(google) == ["1", "2", "1", "2"]
    texts["лист"] = cell_replace(fixture_csv, a_teacher(fixture_csv), "Смит А. А.")
    assert r.refresh(today=TODAY) is True
    days = set(store.snapshot.dates)
    assert dt.date(2026, 9, 2) in days and dt.date(2026, 9, 24) in days


def test_shortened_sheet_corrects_the_search_memory(tmp_path, sent, fixture_csv, monkeypatch):
    """Колледж стёр из старого листа недели, перенесённые в новый: память
    поиска, помнившая старый лист длиннее, поправляется — иначе поиск снова
    и снова брал бы его, а новый лист не читался бы никогда."""
    from whensclass.sources.sheet_memory import SheetIndex

    SheetIndex(tmp_path).remember("лист", "1", dt.date(2026, 9, 2), dt.date(2026, 9, 26))
    monkeypatch.setattr(sheet_index, "resolve_window", lambda *a, **k: [("лист", "1")])
    monkeypatch.setattr(gsheets, "fetch_sheet_csv", lambda gid=None, title=None: fixture_csv)
    monkeypatch.setattr(refresher_mod, "_limits", lambda: FIXTURE)

    r = Refresher(SnapshotStore(tmp_path), tmp_path)
    r.refresh(today=dt.date(2026, 9, 15))
    assert SheetIndex(tmp_path).known["лист"]["to"] == "2026-09-12"
