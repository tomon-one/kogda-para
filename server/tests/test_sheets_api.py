"""Ключ Sheets API и список листов: тревога о мёртвом ключе, ключ не попадает
в журнал и тревогу, прежний список при сбое API, слежка за книгой.
"""

import datetime as dt

import pytest
from test_refresh_failures import TODAY

from whensclass.config import settings
from whensclass.service import refresher as refresher_mod
from whensclass.service.refresher import Refresher
from whensclass.sources import gsheets, sheet_index, sheet_memory
from whensclass.storage.snapshot_store import SnapshotStore

# --- Мёртвый ключ -----------------------------------------------------------


@pytest.mark.parametrize("code", [400, 404])
def test_watch_and_search_share_book_until_gid_dies(monkeypatch, tmp_path, sheet, code):
    from whensclass.service.clock import _zone

    calls = []
    title = "Расписание групп"
    monkeypatch.setattr(settings, "sheets_api_key", "ключ")
    monkeypatch.setattr(sheet_index, "_last_list", [])
    monkeypatch.setattr(sheet_index, "_last_list_at", None)

    def book(key):
        calls.append(str(len(calls) + 1))
        return [gsheets.SheetInfo(title, calls[-1])]

    def resolve(*args, **kwargs):
        item, = sheet_index.list_sheets()
        return [(item.title, item.gid)]

    def csv(gid, title):
        if gid == "1":
            raise _google_says(code)
        return sheet["text"]

    monkeypatch.setattr(gsheets, "list_sheets_via_api", book)
    monkeypatch.setattr(sheet_index, "resolve_window", resolve)
    monkeypatch.setattr(gsheets, "fetch_sheet_csv", csv)
    r = Refresher(SnapshotStore(tmp_path), tmp_path)
    now = dt.datetime.combine(TODAY, dt.time(6), tzinfo=_zone())
    r.poll(now)
    assert calls == ["1", "2"] and r.status == "ok"
    r.poll(now + dt.timedelta(minutes=30))
    assert calls == ["1", "2", "3"]


def test_dead_sheets_key_alerts_after_two_failures(monkeypatch, sent):
    monkeypatch.setattr(sheet_index.settings, "sheets_api_key", "ключ")
    monkeypatch.setattr(sheet_index, "_api_failures", 0)

    def dead(key):
        raise _google_says(403)

    monkeypatch.setattr(gsheets, "list_sheets_via_api", dead)
    monkeypatch.setattr(sheet_index, "_last_list", [])
    _list()
    assert sent == [], "один отказ — чих"
    _list()
    assert len(sent) == 1 and "Sheets API" in sent[0]["message"]
    assert "ключ" not in sent[0]["message"].split("(")[1].split(")")[0]


def _google_says(code: int, url: str = "https://sheets.googleapis.com/v4/spreadsheets/x"):
    import httpx

    request = httpx.Request("GET", url)
    return httpx.HTTPStatusError(
        f"Client error '{code}' for url '{url}'", request=request,
        response=httpx.Response(code, request=request),
    )


def test_network_trouble_is_not_blamed_on_the_key(monkeypatch, sent):
    """Полчаса без связи с Google — не тревога «Проверить ключ»: отказ ключа —
    только ответ Google о ключе или квоте. Когда ключ снова работает, об этом
    говорится."""
    import httpx

    monkeypatch.setattr(sheet_index.settings, "sheets_api_key", "ключ")
    monkeypatch.setattr(sheet_index, "_api_failures", 0)
    failure = {"exc": httpx.ConnectError("нет связи")}

    def api(key):
        if failure["exc"]:
            raise failure["exc"]
        return []

    monkeypatch.setattr(gsheets, "list_sheets_via_api", api)
    monkeypatch.setattr(sheet_index, "_last_list", [])
    for _ in range(3):
        _list()
    assert sent == []
    failure["exc"] = _google_says(403)
    _list()
    _list()
    assert len(sent) == 1
    failure["exc"] = None
    _list()
    assert len(sent) == 2 and "ключ работает" in sent[1]["message"]


def test_google_busy_on_the_sheet_list_is_a_network_blip(monkeypatch):
    """429 и 5xx от Sheets API на списке листов — как у выгрузки листа: сеть
    с полчаса льготы, а не «не нашёл лист» со сбоем у всех сразу."""
    import httpx

    monkeypatch.setattr(sheet_index.settings, "sheets_api_key", "ключ")
    monkeypatch.setattr(sheet_index, "_last_list", [])
    for code in (429, 503):
        def busy(key, code=code):
            raise _google_says(code)

        monkeypatch.setattr(gsheets, "list_sheets_via_api", busy)
        with pytest.raises(httpx.HTTPStatusError):
            sheet_index.list_sheets()
    monkeypatch.setattr(gsheets, "list_sheets_via_api", lambda key: (_ for _ in ()).throw(_google_says(403)))
    with pytest.raises(sheet_index.SheetNotFound):
        sheet_index.list_sheets()


def test_google_asking_to_slow_down_is_not_blamed_on_the_key(monkeypatch, sent):
    """429 — Google просит ходить реже (выгрузке листа он отвечает так же), а не отказ ключа."""
    monkeypatch.setattr(sheet_index.settings, "sheets_api_key", "ключ")
    monkeypatch.setattr(sheet_index, "_api_failures", 0)

    def busy(key):
        raise _google_says(429)

    monkeypatch.setattr(gsheets, "list_sheets_via_api", busy)
    monkeypatch.setattr(sheet_index, "_last_list", [gsheets.SheetInfo("расписание групп 01.-19.09", "1")])
    monkeypatch.setattr(sheet_index, "_last_list_at", dt.datetime.now(dt.UTC))
    for _ in range(3):
        assert [s.gid for s in sheet_index.list_sheets()] == ["1"]
    assert sent == []


def test_recent_list_is_taken_without_asking_google(monkeypatch):
    calls = []
    monkeypatch.setattr(sheet_index.settings, "sheets_api_key", "ключ")
    monkeypatch.setattr(gsheets, "list_sheets_via_api", lambda key: calls.append(key) or [])
    monkeypatch.setattr(sheet_index, "_last_list", [gsheets.SheetInfo("расписание групп 01.-19.09", "1")])
    monkeypatch.setattr(sheet_index, "_last_list_at", dt.datetime.now(dt.UTC) - dt.timedelta(minutes=40))
    assert [s.gid for s in sheet_index.list_sheets(max_age=dt.timedelta(hours=1))] == ["1"]
    assert calls == []
    sheet_index.list_sheets(max_age=dt.timedelta(minutes=30))
    assert calls == ["ключ"]


# --- Ключ в журнале ---------------------------------------------------------


SECRET = "AIzaSyD-секретный-ключ"


def test_key_never_reaches_alert_or_log(monkeypatch, sent, caplog):
    """Исключение httpx несёт полный адрес вместе с ?key=…: подсовываем
    исключение именно с ключом."""
    monkeypatch.setattr(sheet_index.settings, "sheets_api_key", SECRET)
    monkeypatch.setattr(sheet_index, "_api_failures", 0)

    def dead(key):
        raise _google_says(
            403, f"https://sheets.googleapis.com/v4/spreadsheets/x?key={SECRET}&fields=sheets"
        )

    monkeypatch.setattr(gsheets, "list_sheets_via_api", dead)
    monkeypatch.setattr(sheet_index, "_last_list", [])
    with caplog.at_level("WARNING"):
        _list()
        _list()
    assert len(sent) == 1
    assert SECRET not in sent[0]["message"] and SECRET not in caplog.text


def test_google_busy_without_a_previous_list_does_not_carry_the_key(monkeypatch, google):
    """429 на список листов без прежнего списка уходит наверх как есть — его
    печатают заход, слежка за книгой и канарейка. Ключ из адреса туда не
    попадает, а тип и код ответа остаются: по ним решают, сеть это или ключ."""
    import httpx

    key = "AIzaSyD-ключ-в-адресе"
    monkeypatch.setattr(settings, "exit_ssh", None)
    monkeypatch.setattr(sheet_index.settings, "sheets_api_key", key)
    monkeypatch.setattr(sheet_index, "_last_list", [])
    google.reply = httpx.Response(429)
    with pytest.raises(httpx.HTTPStatusError) as caught:
        sheet_index.list_sheets()
    assert caught.value.response.status_code == 429
    assert key not in str(caught.value) and "key=***" in str(caught.value)


def test_key_in_unexpected_error_does_not_leak(tmp_path, sheet, sent, monkeypatch, caplog):
    """То же для «служба споткнулась»: текст исключения идёт в err, тревогу и
    журнал."""
    store = SnapshotStore(tmp_path)
    r = Refresher(store, tmp_path)

    def boom(*args, **kwargs):
        raise RuntimeError(f"GET https://sheets.googleapis.com/?key={SECRET} упал")

    monkeypatch.setattr(refresher_mod, "build_index", boom)
    with caplog.at_level("ERROR"):
        assert r.refresh(today=TODAY) is False
    assert SECRET not in (r.last_error or "")
    assert all(SECRET not in m["message"] for m in sent)


# --- Список листов и слежка за книгой ---------------------------------------


def _list():
    """list_sheets при сбое API без прежнего списка бросает «не найден», а при
    обрыве сети — саму сетевую ошибку."""
    import httpx

    try:
        return sheet_index.list_sheets()
    except (sheet_index.SheetNotFound, httpx.TransportError):
        return None


def test_failed_api_keeps_the_last_list_and_there_is_no_xlsx(monkeypatch, sent):
    """При сбое API — прежний список от API, если он свежий, иначе «не найден»;
    книгу в xlsx не качаем: gid она не даёт."""
    from whensclass.sources.gsheets import SheetInfo

    monkeypatch.setattr(sheet_index.settings, "sheets_api_key", "ключ")
    monkeypatch.setattr(sheet_index, "_last_list", [])
    state = {"ok": True}

    def api(key):
        if state["ok"]:
            return [SheetInfo(title="расписание групп", gid="1")]
        raise _google_says(403)

    monkeypatch.setattr(gsheets, "list_sheets_via_api", api)
    assert [s.gid for s in sheet_index.list_sheets()] == ["1"]
    state["ok"] = False
    assert [s.gid for s in sheet_index.list_sheets()] == ["1"], "прежний список"
    monkeypatch.setattr(sheet_index, "_last_list", [])
    with pytest.raises(sheet_index.SheetNotFound, match="не ответил"):
        sheet_index.list_sheets()
    monkeypatch.setattr(sheet_index.settings, "sheets_api_key", None)
    with pytest.raises(sheet_index.SheetNotFound, match="ключа Sheets API нет"):
        sheet_index.list_sheets()


def test_new_group_sheet_rejected_by_search_is_looked_at_again(tmp_path, monkeypatch):
    """Лист «групп», заведённый пустым, поиск отвергает, а заполненный позже
    слежка перепроверяет, а не ждёт ночи."""
    from whensclass.sources.gsheets import SheetInfo

    monkeypatch.setattr(settings, "sheets_api_key", "ключ")
    books = [[SheetInfo(title="расписание групп 21.-26.09", gid="1", hidden=False)]]
    monkeypatch.setattr(sheet_index, "list_sheets", lambda: books[-1])
    r = Refresher(SnapshotStore(tmp_path), tmp_path)
    calls = []
    monkeypatch.setattr(r, "refresh", lambda force=False: calls.append(force) or False)
    r.look_for_new_sheet()
    books.append(books[-1] + [SheetInfo(title="расписание групп 28.09-03.10", gid="2",
                                        hidden=False)])
    r.look_for_new_sheet()
    r.look_for_new_sheet()
    assert calls == [True, True], "пустой новый лист — посмотреть ещё раз"
    sheet_memory.SheetIndex(tmp_path).remember(
        "расписание групп 28.09-03.10", "2", dt.date(2026, 9, 28), dt.date(2026, 10, 3)
    )
    r.look_for_new_sheet()
    r.look_for_new_sheet()
    assert calls == [True, True, True], "принятый — больше не трогаем"


def test_watch_baseline_survives_restart(tmp_path, monkeypatch):
    """Лист, заведённый, пока служба перезапускалась, — новый для первого
    взгляда после запуска: базовая линия на диске."""
    from whensclass.sources.gsheets import SheetInfo

    monkeypatch.setattr(settings, "sheets_api_key", "ключ")
    books = [[SheetInfo(title="расписание групп 21.-26.09", gid="1")]]
    monkeypatch.setattr(sheet_index, "list_sheets", lambda: books[-1])
    first = Refresher(SnapshotStore(tmp_path), tmp_path)
    first.look_for_new_sheet()
    books.append(books[-1] + [SheetInfo(title="расписание групп 28.09-03.10", gid="2")])
    restarted = Refresher(SnapshotStore(tmp_path), tmp_path)
    calls = []
    monkeypatch.setattr(restarted, "refresh", lambda force=False: calls.append(force) or False)
    restarted.look_for_new_sheet()
    assert calls == [True]


def test_rejected_group_sheet_is_retried_after_six_hours_and_after_restart(tmp_path, monkeypatch):
    """Пустой лист «групп», заполненный позже шести часов, — не до ночи:
    дальше перепроверка реже, и перезапуск её не теряет."""
    from whensclass.sources.gsheets import SheetInfo

    monkeypatch.setattr(settings, "sheets_api_key", "ключ")
    books = [[SheetInfo(title="расписание групп 21.-26.09", gid="1", hidden=False)]]
    monkeypatch.setattr(sheet_index, "list_sheets", lambda: books[-1])
    r = Refresher(SnapshotStore(tmp_path), tmp_path)
    calls = []
    monkeypatch.setattr(r, "refresh", lambda force=False: calls.append(force) or False)
    r.look_for_new_sheet()
    books.append(books[-1] + [SheetInfo(title="расписание групп 28.09-03.10", gid="2", hidden=False)])
    searches = []
    for look in range(1, 29):
        before = len(calls)
        r.look_for_new_sheet()
        if len(calls) > before:
            searches.append(look)
    assert searches == [*range(1, 14), 17, 21, 25]

    again = Refresher(SnapshotStore(tmp_path), tmp_path)
    monkeypatch.setattr(again, "refresh", lambda force=False: calls.append(force) or False)
    before = len(calls)
    for _ in range(4):
        again.look_for_new_sheet()
    assert len(calls) == before + 1, "перезапуск не забыл непринятый лист"


def test_missing_key_is_told_to_the_owner(monkeypatch, sent):
    """Ключ пропал из env — тревога, а не месяцы тишины на памяти листов."""
    monkeypatch.setattr(sheet_index.settings, "sheets_api_key", None)
    with pytest.raises(sheet_index.SheetNotFound):
        sheet_index.list_sheets()
    assert len(sent) == 1 and "Ключа Sheets API нет" in sent[0]["message"]
