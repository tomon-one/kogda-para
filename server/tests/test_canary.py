"""Канарейка (tools/check_source.py): тем же путём, что служба, и без паники
на каникулах."""

import datetime as dt
import importlib.util
import pathlib
import time

import pytest

from whensclass.config import settings
from whensclass.domain.models import SheetPlace
from whensclass.parser.csv_schedule import FIXTURE, Limits
from whensclass.parser.native import parse_group_sheet
from whensclass.service import alerts, clock
from whensclass.storage.snapshot_store import SnapshotStore

ROOT = pathlib.Path(__file__).resolve().parents[2]


@pytest.fixture
def canary(monkeypatch, tmp_path, fixture_csv):
    spec = importlib.util.spec_from_file_location("check_source", ROOT / "tools/check_source.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    sent = []
    monkeypatch.setattr(settings, "ntfy_topic", "тема")
    monkeypatch.setattr(
        alerts, "notify",
        lambda kind, text, force=False, good=False, quiet=False, window=0: sent.append(
            (kind, quiet)
        ) or True,
    )
    monkeypatch.setattr(module.sheet_index, "resolve_for", lambda *a, **k: ("лист", "1"))
    monkeypatch.setattr(module.gsheets, "fetch_sheet_csv", lambda gid=None, title=None: fixture_csv)
    monkeypatch.setattr(module, "_limits", lambda: FIXTURE)
    monkeypatch.setattr(module, "cert_days_left", lambda host: 60)
    monkeypatch.setattr("sys.argv", ["check_source.py", "--quiet", "--state-dir", str(tmp_path)])
    return module, sent


def test_canary_observes_pause_from_service(canary, monkeypatch, tmp_path):
    module, sent = canary
    (tmp_path / "sheets-pause.json").write_text(str(time.time_ns() // 1_000_000 + 60_000))
    monkeypatch.setattr(settings, "state_dir", str(tmp_path / "other"))
    monkeypatch.setattr(module, "check_sheet", lambda *_: pytest.fail("ещё действует пауза"))
    assert module.main() == 0 and sent == []


def test_canary_reuses_csv_selected_by_search(canary, monkeypatch, fixture_csv):
    module, _ = canary

    def resolve(today, state, *, deep, downloaded):
        downloaded["1"] = fixture_csv
        return "лист", "1"

    monkeypatch.setattr(module, "_today", lambda: dt.date(2026, 9, 8))
    monkeypatch.setattr(module.sheet_index, "resolve_for", resolve)
    monkeypatch.setattr(module.gsheets, "fetch_sheet_csv", lambda **kw: pytest.fail("повторная загрузка"))
    assert module.main() == 0


def test_search_and_final_parse_share_one_budget(canary, monkeypatch, fixture_csv, capsys):
    module, sent = canary
    elapsed = 0
    monkeypatch.setattr(clock, "monotonic", lambda: elapsed)
    monkeypatch.setattr(module, "_today", lambda: dt.date(2026, 9, 8))

    def resolve(*args, **kwargs):
        nonlocal elapsed
        elapsed += clock.REFRESH_SECONDS - 1
        return "лист", "1"

    def fetch(**kwargs):
        nonlocal elapsed
        elapsed += 2
        return fixture_csv

    monkeypatch.setattr(module.sheet_index, "resolve_for", resolve)
    monkeypatch.setattr(module.gsheets, "fetch_sheet_csv", fetch)
    assert module.main() == 2 and sent == [("canary-fetch", False)]
    assert "не успели проверить расписание" in capsys.readouterr().out


def test_holidays_are_one_quiet_note_not_a_daily_alarm(canary, monkeypatch):
    """Лист кончился 12.09, а сегодня 01.10 — каникулы: код 0 и тихая
    тревога, а не звонок каждое утро и failed юнита."""
    module, sent = canary
    monkeypatch.setattr(module, "_today", lambda: dt.date(2026, 10, 1))
    assert module.main() == 0
    assert sent == [("canary-holiday", True)]


def test_school_day_past_the_sheet_is_still_an_alarm(canary, monkeypatch):
    module, sent = canary
    monkeypatch.setattr(module, "_today", lambda: dt.date(2026, 9, 14))
    assert module.main() == 1
    assert sent == [("canary-coverage", False)]


def test_limits_come_from_the_service_settings(canary, monkeypatch, tmp_path):
    """Пороги — те же, что у службы, а не зашитые FULL_SHEET: рычаги настроек
    должны доходить и до канарейки."""
    module, sent = canary
    monkeypatch.setattr(module, "_today", lambda: dt.date(2026, 9, 8))
    assert module.main() == 0 and sent == []
    assert not SnapshotStore(tmp_path).path.exists()


def test_certificate_close_to_expiry_is_an_alarm(canary, monkeypatch):
    """Канарейка сверяет срок сертификата, который nginx отдаёт на деле, а не
    файла: хук перезагрузки после продления может и не сработать."""
    module, sent = canary
    monkeypatch.setattr(module, "_today", lambda: dt.date(2026, 9, 8))
    monkeypatch.setattr(module, "cert_days_left", lambda host: 10)
    module.main()
    assert ("canary-cert", False) in sent


def test_wrong_certificate_is_an_alarm_but_network_is_not(canary, monkeypatch):
    """Чужой или самоподписанный сертификат на домене — тревога, а не только
    строка в журнале. Таймаут — не беда канарейки."""
    import ssl

    module, sent = canary
    monkeypatch.setattr(module, "_today", lambda: dt.date(2026, 9, 8))

    def bad(host):
        raise ssl.SSLCertVerificationError("self-signed certificate")

    monkeypatch.setattr(module, "cert_days_left", bad)
    module.main()
    assert ("canary-cert-bad", False) in sent
    sent.clear()

    def slow(host):
        raise TimeoutError("timed out")

    monkeypatch.setattr(module, "cert_days_left", slow)
    module.main()
    assert not any(kind.startswith("canary-cert") for kind, _ in sent)


def test_closed_table_during_the_search_is_an_alarm_not_a_crash(canary, monkeypatch):
    """Закрытая таблица при поиске листа — тревога, а не трассировка."""
    module, sent = canary

    def closed(*args, **kwargs):
        raise module.gsheets.SheetClosed("страница входа")

    monkeypatch.setattr(module.sheet_index, "resolve_for", closed)
    monkeypatch.setattr(module, "_today", lambda: dt.date(2026, 9, 8))
    assert module.main() == 2
    assert sent == [("canary-closed", False)]


def test_unfinished_future_sheet_is_still_a_format_alarm(canary, monkeypatch, capsys):
    module, sent = canary
    monkeypatch.setattr(module, "_today", lambda: dt.date(2026, 9, 1))
    monkeypatch.setattr(module, "_limits", lambda: Limits(3, 2, 1000))
    assert module.main() == 2
    assert sent == [("canary-format", False)]
    assert "ожидал не меньше 1000" in capsys.readouterr().out


@pytest.mark.parametrize("erased, status, alarm, reason", [
    ("ГД-1125", 2, "canary-format", "пропало имя группы ГД-1125"),
    ("03.09.2026", 0, None, "ВНИМАНИЕ: не прочитан день"),
    (None, 1, "canary-coverage", "вне листа"),
])
def test_canary_compares_without_publishing(
    canary, monkeypatch, tmp_path, fixture_csv, capsys, erased, status, alarm, reason,
):
    from test_refresh_failures import weeks_later

    module, sent = canary
    monkeypatch.setattr(module, "_today", lambda: dt.date(2026, 9, 8))
    store = SnapshotStore(tmp_path)
    snapshot = parse_group_sheet(fixture_csv, "лист", "1", FIXTURE)
    store.put(snapshot, dt.datetime(2026, 9, 8, tzinfo=dt.UTC))
    before = store.path.read_bytes()
    text = fixture_csv.replace(erased, "") if erased else weeks_later(fixture_csv, 2)
    monkeypatch.setattr(module.gsheets, "fetch_sheet_csv", lambda **kw: text)
    assert module.main() == status
    assert reason in capsys.readouterr().out
    assert sent == ([(alarm, False)] if alarm else [])
    assert store.path.read_bytes() == before and not store.previous.exists()


@pytest.mark.parametrize("sheets, gid, shifted, reason", [
    (1, "2", False, "пропали все пары"),
    (2, "2", False, None),
    (2, "1", False, "пропали все пары"),
    (1, "1", True, "сдвиг колонок"),
])
def test_canary_checks_the_day_against_the_sheet_it_came_from(
    canary, monkeypatch, tmp_path, capsys, sheets, gid, shifted, reason,
):
    """Пустой каркас дат следующего листа допустим, очистка своего дня — нет."""
    module, sent = canary
    monkeypatch.setattr(module, "_today", lambda: dt.date(2026, 9, 8))
    header = ",," + ",".join(f"Дисциплина Преподаватель Г-{i},,,Ауд." for i in range(20))
    blocks = [f",Физика,,,{i + 101}" for i in range(20)]
    lessons = "".join(blocks)
    sheet = f"{header}\n08.09.2026,1{lessons}\n,\n09.09.2026,1"
    snapshot = parse_group_sheet(sheet + lessons + "\n,\n", "лист", gid, FIXTURE)
    if sheets == 2:
        snapshot.sheet_columns = {i: snapshot.sheet_columns[gid] for i in ("1", "2")}
        snapshot.places[snapshot.dates[0]] = SheetPlace("1", 2)
    SnapshotStore(tmp_path).put(snapshot, dt.datetime(2026, 9, 8, tzinfo=dt.UTC))
    cells = "".join(blocks[1:]) if shifted else ""
    monkeypatch.setattr(module.gsheets, "fetch_sheet_csv", lambda **kw: sheet + cells + "\n,\n")
    if reason is None:
        assert module.main() == 0 and sent == []
    else:
        assert module.main() == 2 and sent == [("canary-format", False)]
        assert reason in capsys.readouterr().out
