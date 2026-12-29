"""Заход обновления падает громко: stale, тревога, архив — но не молча.

Здесь пути, где обновление легко остановить без сигнала или сигналить не тем:
тревога о диске на каждом заходе, повтор тревоги после перезапуска посреди
сбоя, «сбой» на телефонах от чиха Google, страница входа под видом «формата»,
смерть посреди разбора без следов.

Общие для тестов захода `sent` и `sheet` — в conftest.py.
"""

import datetime as dt

import httpx
import pytest

from whensclass.config import settings
from whensclass.parser.csv_schedule import FIXTURE
from whensclass.parser.export import parse_csv
from whensclass.service import alerts
from whensclass.service import refresher as refresher_mod
from whensclass.service.failing import FETCH_GRACE
from whensclass.service.refresher import Refresher
from whensclass.sources import gsheets, sheet_index
from whensclass.storage import history
from whensclass.storage.snapshot_store import SnapshotStore

TODAY = dt.date(2026, 9, 8)


def cell_replace(text: str, old: str, new: str) -> str:
    assert old in text, old
    return text.replace(old, new, 1)


def weeks_later(fixture_csv: str, weeks: int) -> str:
    """Тот же лист, но даты на `weeks` недель позже (дни недели те же)."""
    import re

    def move(m):
        day = dt.date(int(m.group(3)), int(m.group(2)), int(m.group(1)))
        day += dt.timedelta(weeks=weeks)
        return f"{day:%d.%m.%Y}"

    return re.sub(r"\b(\d{2})\.(\d{2})\.(\d{4})\b", move, fixture_csv)


def a_teacher(fixture_csv) -> str:
    """Какое-нибудь имя преподавателя из фикстуры — чтобы испортить его ячейку."""
    snapshot = parse_csv(fixture_csv, "ф", FIXTURE)
    return next(t for by in snapshot.schedule.values() for ls in by.values() for x in ls
                for t in x.teachers)


def test_rust_failure_keeps_snapshot_and_retry_publishes_changes(tmp_path, sheet, sent, monkeypatch):
    from whensclass.parser import native

    store = SnapshotStore(tmp_path)
    refresher = Refresher(store, tmp_path)
    assert refresher.refresh(today=TODAY)
    old = store.snapshot
    old_file = (tmp_path / "snapshot.json").read_bytes()
    sheet["text"] = cell_replace(sheet["text"], "Математика", "Алгебра")
    changed = []
    refresher.on_update = lambda *args: changed.append(args[2])
    with monkeypatch.context() as patch:
        patch.setattr(native, "BINARY", tmp_path / "missing-parser")
        assert not refresher.refresh(today=TODAY, force=True)
    assert refresher.status == "stale"
    assert store.snapshot is old
    assert (tmp_path / "snapshot.json").read_bytes() == old_file
    assert not changed
    assert refresher.refresh(today=TODAY, force=True)
    assert refresher.status == "ok"
    assert store.snapshot.schedule != old.schedule
    assert changed == [store.snapshot]


def test_unexpected_error_in_refresh_is_loud(tmp_path, sheet, sent, monkeypatch):
    """Любое исключение захода — stale и тревога, а не тишина в планировщике."""
    store = SnapshotStore(tmp_path)
    r = Refresher(store, tmp_path)
    assert r.refresh(today=TODAY) is True

    def boom(*args, **kwargs):
        raise RuntimeError("что-то новое")

    monkeypatch.setattr(refresher_mod, "build_index", boom)
    assert r.refresh(today=TODAY, force=True) is False
    assert r.status == "stale"
    assert "RuntimeError" in r.last_error
    assert any("RuntimeError" in b["message"] for b in sent)


def test_crash_trace_in_the_log_hides_the_api_key(tmp_path, sheet, sent, monkeypatch, caplog):
    """Ключ Sheets из цепочки исключений не попадает в журнал."""
    store = SnapshotStore(tmp_path)
    r = Refresher(store, tmp_path)

    def boom(*args, **kwargs):
        try:
            raise ValueError("GET https://sheets.googleapis.com/v4/x?key=СЕКРЕТ&fields=y")
        except ValueError as inner:
            raise RuntimeError("список листов") from inner

    monkeypatch.setattr(refresher_mod, "build_index", boom)
    r.refresh(today=TODAY)
    assert "заход обновления упал" in caplog.text and "СЕКРЕТ" not in caplog.text


def test_bad_snapshot_on_disk_does_not_break_teachers(tmp_path, fixture_csv):
    """Снимок, записанный старой службой с именем «.», поднимается и отвечает."""
    snapshot = parse_csv(fixture_csv, "ф", FIXTURE)
    by = next(iter(snapshot.schedule.values()))
    day = next(iter(by))
    lesson = by[day][0]
    by[day][0] = type(lesson)(**{**lesson.__dict__, "teachers": lesson.teachers + (".",)})
    store = SnapshotStore(tmp_path)
    store.put(snapshot, dt.datetime(2026, 9, 8, tzinfo=dt.UTC))
    again = SnapshotStore(tmp_path)
    assert again.load()
    assert "." not in again.teachers.names.values()


# --- Архив ------------------------------------------------------------------


def test_today_gate_rejection_is_archived(tmp_path, sheet, sent, fixture_csv):
    store = SnapshotStore(tmp_path)
    r = Refresher(store, tmp_path)
    assert r.refresh(today=TODAY) is True

    before = store.snapshot
    sheet["text"] = weeks_later(fixture_csv, 2)
    assert r.refresh(today=TODAY, force=True) is False
    assert store.snapshot is before and r.status == "stale"
    assert "не покрывает" in r.last_error
    rejected = list((tmp_path / "history" / "656498718").glob("*-rejected.csv.gz"))
    assert rejected and rejected[0].with_suffix("").with_suffix(".txt").exists()


def test_text_accepted_after_rejection_is_archived(tmp_path):
    history.archive(tmp_path, "1", "лист", "abcdef0123", rejected="причина")
    assert history.archive(tmp_path, "1", "лист", "abcdef0123") is not None


@pytest.mark.parametrize("reason", [None, "причина"])
def test_archive_duplicate_skips_encoding_only_while_copy_exists(tmp_path, reason):
    class Duplicate(str):
        def encode(self, *args, **kwargs):
            pytest.fail("дубль не должен заново кодироваться")

    path = history.archive(tmp_path, "1", "лист", "abcdef0123", rejected=reason)
    assert path is not None
    assert history.archive(tmp_path, "1", Duplicate("лист"), "abcdef0123", rejected=reason) is None
    path.unlink()
    assert history.archive(tmp_path, "1", "лист", "abcdef0123", rejected=reason) is not None


def test_old_copies_are_pruned_in_every_sheet_folder(tmp_path):
    import os
    old = tmp_path / "history" / "прежний" / "2026-01-01-0000-deadbeef.csv.gz"
    old.parent.mkdir(parents=True)
    old.write_bytes(b"x")
    os.utime(old, (0, 0))
    unrelated = old.with_name("notes.txt")
    unrelated.write_bytes(b"keep")
    os.utime(unrelated, (0, 0))
    outside = tmp_path / "outside" / old.name
    outside.parent.mkdir()
    outside.write_bytes(b"keep")
    os.utime(outside, (0, 0))
    (tmp_path / "history" / "link").symlink_to(outside.parent, target_is_directory=True)
    history.archive(tmp_path, "нынешний", "лист", "0123456789")
    assert not old.exists()
    assert unrelated.exists()
    assert outside.exists()


# --- Диск -------------------------------------------------------------------


def test_disk_alert_is_not_repeated_every_refresh(tmp_path, sheet, sent, monkeypatch, fixture_csv):
    store = SnapshotStore(tmp_path)
    r = Refresher(store, tmp_path)

    def full(*args, **kwargs):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(store, "_write", full)
    for i in range(4):
        sheet["text"] = fixture_csv + "\n" * i
        r.refresh(today=TODAY, force=True)
    assert sum(1 for b in sent if "диск" in b["message"]) == 1


# --- Перезапуск посреди сбоя ------------------------------------------------


def test_restart_during_failure_does_not_repeat_alert(tmp_path, sent, fixture_csv):
    store = SnapshotStore(tmp_path)
    store.put(parse_csv(fixture_csv, "ф", FIXTURE), dt.datetime(2026, 9, 8, tzinfo=dt.UTC))
    Refresher(store, tmp_path)._fail("формат таблицы изменился: x", kind="format")
    assert len(sent) == 1
    alerts._last_sent.clear()           # новый процесс — пустая память
    again = Refresher(store, tmp_path)  # поднимает failing.json
    again._fail("формат таблицы изменился: x", kind="format")
    assert len(sent) == 1, "тревога уже уходила — окно тишины переживает перезапуск"


# --- Чих Google -------------------------------------------------------------


def test_network_blip_is_not_shown_as_failure(tmp_path, sent, fixture_csv):
    store = SnapshotStore(tmp_path)
    store.put(parse_csv(fixture_csv, "ф", FIXTURE), dt.datetime(2026, 9, 8, tzinfo=dt.UTC))
    r = Refresher(store, tmp_path)
    r._fail("таблица не прочиталась: ReadTimeout", kind="fetch")
    assert r.status == "ok" and sent == []
    # Полчаса спустя — уже сбой, и наружу, и владельцу.
    r.failing_since -= FETCH_GRACE
    r._fetch_since -= FETCH_GRACE
    r._fail("таблица не прочиталась: ReadTimeout", kind="fetch")
    assert r.status == "stale" and len(sent) == 1
    # Не сеть — показывать сразу, даже если началось с чиха.
    r2 = Refresher(store, tmp_path / "другой")
    (tmp_path / "другой").mkdir()
    r2._fail("таблица не прочиталась: ReadTimeout", kind="fetch")
    r2._fail("формат таблицы изменился: x", kind="format")
    assert r2.status == "stale"


# --- Страница входа ---------------------------------------------------------


def test_html_instead_of_csv_is_closed_sheet(google):
    google.reply = httpx.Response(200, html="<!DOCTYPE html><html>Вход</html>")
    with pytest.raises(gsheets.SheetClosed):
        gsheets.fetch_sheet_csv(gid="1")


def test_closed_sheet_alerts_at_once(tmp_path, sheet, sent, monkeypatch, fixture_csv):
    store = SnapshotStore(tmp_path)
    r = Refresher(store, tmp_path)
    assert r.refresh(today=TODAY) is True

    def closed(gid=None, title=None):
        raise gsheets.SheetClosed("пришла страница")

    monkeypatch.setattr(gsheets, "fetch_sheet_csv", closed)
    r.refresh(today=TODAY, force=True)
    assert r.status == "stale" and "закрыта" in r.last_error and len(sent) == 1


def test_huge_sheet_is_refused_before_parsing(monkeypatch, google):
    """Лист больше предела не разбирается: в 512 МБ службы разбор такого
    упал бы на каждом заходе."""

    monkeypatch.setattr(gsheets, "MAX_SHEET_CHARS", 100)
    google.reply = httpx.Response(200, text="Дата,ИСП-924/1\n" + "x" * 200)
    with pytest.raises(gsheets.SheetTooLarge):
        gsheets.fetch_sheet_csv(gid="1", title="лист")


def test_huge_sheet_keeps_the_snapshot_and_alerts(tmp_path, sheet, sent, monkeypatch):
    store = SnapshotStore(tmp_path)
    r = Refresher(store, tmp_path)
    assert r.refresh(today=TODAY) is True
    before = store.snapshot

    def huge(gid=None, title=None):
        raise gsheets.SheetTooLarge("лист — 30 000 000 знаков", title)

    monkeypatch.setattr(gsheets, "fetch_sheet_csv", huge)
    assert r.refresh(today=TODAY, force=True) is False
    assert r.status == "stale" and "формат" in r.last_error and len(sent) == 1
    assert store.snapshot is before


# --- Смерть посреди разбора -------------------------------------------------


def test_crash_mid_refresh_twice_is_reported(tmp_path, sheet, sent, fixture_csv):
    store = SnapshotStore(tmp_path)
    store.put(parse_csv(fixture_csv, "ф", FIXTURE), dt.datetime(2026, 9, 8, tzinfo=dt.UTC))
    (tmp_path / "refresh.running").write_text("2", "utf-8")  # два захода не кончились
    r = Refresher(store, tmp_path)
    r.refresh(today=TODAY)
    assert any("умерла посреди захода" in b["message"] for b in sent)
    assert not (tmp_path / "refresh.running").exists()


def test_single_interrupted_refresh_is_quiet(tmp_path, sheet, sent):
    (tmp_path / "refresh.running").write_text("1", "utf-8")  # выкладка посреди захода
    r = Refresher(SnapshotStore(tmp_path), tmp_path)
    assert r.refresh(today=TODAY) is True
    assert sent == []


def test_stop_by_command_mid_refresh_is_not_a_crash(tmp_path, sheet, sent):
    """Выкладка останавливает службу посреди захода: сколько бы раз подряд, это
    не смерть от памяти — тревоги нет. А прежний настоящий обрыв помнится."""
    for _ in range(3):
        r = Refresher(SnapshotStore(tmp_path), tmp_path)
        r._mark_running()
        r.stopping()
    assert not (tmp_path / "refresh.running").exists()
    (tmp_path / "refresh.running").write_text("1", "utf-8")
    r = Refresher(SnapshotStore(tmp_path), tmp_path)
    r._mark_running()
    r.stopping()
    assert (tmp_path / "refresh.running").read_text("utf-8") == "1"
    assert sent == []


def test_network_blip_during_format_failure_is_not_a_new_alarm(tmp_path, sent, fixture_csv):
    """Лист отвергнут по формату, через час один таймаут Google. Льгота сети —
    от первого сетевого отказа, а не от начала сбоя: тревоги «таблица не
    прочиталась» нет, и err не подменяется сетевым. Окно тишины после
    перезапуска помнится для каждого вида."""
    store = SnapshotStore(tmp_path)
    store.put(
        parse_csv(fixture_csv, "ф", FIXTURE), dt.datetime(2026, 9, 8, tzinfo=dt.UTC)
    )
    r = Refresher(store, tmp_path)
    r._fail("формат таблицы изменился: x", kind="format")
    assert len(sent) == 1
    r.failing_since -= dt.timedelta(hours=1)
    r._fail("таблица не прочиталась: ReadTimeout", kind="fetch")
    assert len(sent) == 1, "один таймаут посреди отказа по формату — не тревога"
    assert r.last_error.startswith("формат таблицы изменился")

    # Сеть лежит полчаса подряд — тревога о сети, и после перезапуска окно
    # тишины помнится и для неё, и для формата.
    r._fetch_since -= FETCH_GRACE
    r._fail("таблица не прочиталась: ReadTimeout", kind="fetch")
    assert len(sent) == 2
    alerts._last_sent.clear()
    again = Refresher(store, tmp_path)
    again._fail("формат таблицы изменился: x", kind="format")
    assert len(sent) == 2, "формат уже сказан — окно тишины пережило перезапуск"


def test_freeze_is_stale_at_once_without_touching_the_sheet(
    tmp_path, sheet, sent, monkeypatch
):
    """WHENSCLASS_FREEZE — сразу stale на прежнем снимке, в сеть не ходим,
    тревог нет."""
    store = SnapshotStore(tmp_path)
    r = Refresher(store, tmp_path)
    assert r.refresh(today=TODAY) is True
    before = store.snapshot

    def no_network(*args, **kwargs):
        raise AssertionError("замороженная служба в таблицу не ходит")

    monkeypatch.setattr(gsheets, "fetch_sheet_csv", no_network)
    monkeypatch.setattr(sheet_index, "resolve_window", no_network)
    monkeypatch.setattr(settings, "freeze", True)
    assert r.refresh(today=TODAY, force=True) is False
    assert r.status == "stale" and "заморожено" in r.last_error
    assert store.snapshot is before and sent == []
    assert r.look_for_new_sheet() is False


def test_recovery_requires_a_durable_snapshot(
    tmp_path, sheet, sent, monkeypatch, fixture_csv
):
    """Новый снимок не публикуется и не рассылается до успешной записи."""
    store = SnapshotStore(tmp_path)
    r = Refresher(store, tmp_path)
    assert r.refresh(today=TODAY) is True
    r._fail("формат таблицы изменился: x", kind="format")

    def full(*args, **kwargs):
        raise OSError("места нет")

    previous = store.read_view()
    on_update = []
    r.on_update = lambda *args: on_update.append(args)
    monkeypatch.setattr(store, "_write", full)
    sheet["text"] = cell_replace(fixture_csv, a_teacher(fixture_csv), "Смит А. А.")
    assert r.refresh(today=TODAY, force=True) is False
    assert r.status == "stale" and r.failing_since is not None
    assert store.read_view() == previous
    assert not on_update
    assert not any("снова обновляется" in m["message"] for m in sent)
    assert any("не записался" in m["message"] for m in sent)


def test_disk_alert_window_survives_restart_and_recovery_is_told(
    tmp_path, sheet, sent, monkeypatch
):
    """Окно тишины тревоги о диске переживает перезапуск посреди той же беды,
    а «починилось» приходит."""
    store = SnapshotStore(tmp_path)

    def full(*args, **kwargs):
        raise OSError("места нет")

    monkeypatch.setattr(store, "put", full)
    r = Refresher(store, tmp_path)
    r.refresh(today=TODAY)
    assert sum("не записался" in m["message"] for m in sent) == 1
    alerts._last_sent.clear()
    again = Refresher(store, tmp_path)
    again.refresh(today=TODAY, force=True)
    assert sum("не записался" in m["message"] for m in sent) == 1, "окно пережило перезапуск"
    fresh = SnapshotStore(tmp_path)
    healed = Refresher(fresh, tmp_path)
    assert healed.refresh(today=TODAY, force=True) is True
    assert any("снова обновляется" in m["message"] for m in sent)


def test_network_grace_is_half_an_hour_by_the_clock(tmp_path, sent, fixture_csv):
    """Льгота — минутами по часам, а не относительно самой константы: иначе
    прошёл бы и FETCH_GRACE в секунду."""
    store = SnapshotStore(tmp_path)
    store.put(
        parse_csv(fixture_csv, "ф", FIXTURE), dt.datetime(2026, 9, 8, tzinfo=dt.UTC)
    )
    r = Refresher(store, tmp_path)
    r._fail("таблица не прочиталась: ReadTimeout", kind="fetch")
    r.failing_since -= dt.timedelta(minutes=29)
    r._fetch_since -= dt.timedelta(minutes=29)
    r._fail("таблица не прочиталась: ReadTimeout", kind="fetch")
    assert r.status == "ok" and sent == []
    r.failing_since -= dt.timedelta(minutes=2)
    r._fetch_since -= dt.timedelta(minutes=2)
    r._fail("таблица не прочиталась: ReadTimeout", kind="fetch")
    assert r.status == "stale" and len(sent) == 1


def test_snapshot_survives_the_disk_whole(tmp_path, fixture_csv):
    """Снимок на диске сверяется целиком, а не по одному полю: иначе забытое
    новое поле пары не заметить."""
    from whensclass.parser.export import parse_export

    snapshot = parse_export(fixture_csv, "лист", "656498718", limits=FIXTURE)
    store = SnapshotStore(tmp_path)
    store.put(snapshot, dt.datetime(2026, 9, 8, tzinfo=dt.UTC))
    loaded = SnapshotStore(tmp_path)
    assert loaded.load()
    assert loaded.snapshot == snapshot
