"""Запись файлов состояния: целиком, со своим временным файлом, только службе."""

import datetime as dt
import json
import stat
import threading
from concurrent.futures import ThreadPoolExecutor

import pytest

from whensclass.parser.csv_schedule import FIXTURE
from whensclass.parser.export import parse_csv
from whensclass.storage import atomic
from whensclass.storage.atomic import write_json
from whensclass.storage.snapshot_store import SnapshotStore


@pytest.mark.parametrize("committed", [True, False])
def test_publish_timeout_resolves_against_bytes_on_disk(tmp_path, monkeypatch, fixture_csv, committed):
    from whensclass.parser import native
    from whensclass.service.clock import RefreshTimeout

    store = SnapshotStore(tmp_path)
    start = dt.datetime(2026, 9, 8, tzinfo=dt.UTC)
    after = start + dt.timedelta(minutes=5)
    before = parse_csv(fixture_csv, "первый", FIXTURE)
    second = parse_csv(fixture_csv, "второй", FIXTURE)
    store.put(before, start)
    run = native._run

    def expired(*args):
        if committed:
            run(*args)
        raise RefreshTimeout("время вышло")

    monkeypatch.setattr(native, "_run", expired)
    if committed:
        store.put(second, after)
    else:
        with pytest.raises(RefreshTimeout):
            store.put(second, after)
    again = SnapshotStore(tmp_path)
    assert again.load()
    assert again.generated == store.generated == (after if committed else start)
    assert again.snapshot.sheet_title == store.snapshot.sheet_title == ("второй" if committed else "первый")


@pytest.mark.parametrize("broken", ["{", "[]", '{"generated":"2026-09-10T00:00:00Z","snapshot":{}}'])
def test_publish_after_corruption_preserves_good_backup(tmp_path, fixture_csv, broken):
    store = SnapshotStore(tmp_path)
    start = dt.datetime(2026, 9, 8, tzinfo=dt.UTC)
    data = parse_csv(fixture_csv, "лист", FIXTURE)
    store.put(data, start)
    original = store.path.read_bytes()
    store.put(data, start + dt.timedelta(minutes=5))
    store.path.write_text(broken)
    store.put(data, start + dt.timedelta(minutes=10))
    assert store.previous.read_bytes() == original
    assert all(stat.S_IMODE(path.stat().st_mode) == 0o600 for path in (store.path, store.previous))
    again = SnapshotStore(tmp_path)
    assert again.load() and again.generated == start + dt.timedelta(minutes=10)


def test_slow_save_keeps_previous_view_readable(tmp_path, monkeypatch, fixture_csv):
    store = SnapshotStore(tmp_path)
    start = dt.datetime(2026, 9, 8, tzinfo=dt.UTC)
    store.put(parse_csv(fixture_csv, "первый", FIXTURE), start)
    before = store.read_view(True)
    after = parse_csv(fixture_csv, "второй", FIXTURE)
    entered, finish = threading.Event(), threading.Event()
    write = store._write

    def slow(*args):
        entered.set()
        assert finish.wait(5)
        write(*args)

    monkeypatch.setattr(store, "_write", slow)
    with ThreadPoolExecutor(max_workers=2) as pool:
        writer = pool.submit(store.put, after, start + dt.timedelta(minutes=5))
        try:
            assert entered.wait(5)
            assert pool.submit(store.read_view, True).result(timeout=2) == before
        finally:
            finish.set()
        writer.result()
    snapshot, generated, teachers = store.read_view(True)
    assert snapshot is after and generated > start and teachers is not before[2]


def test_file_is_private_and_whole(tmp_path):
    """0600: в push.json адреса подписок и их ключи, а машина общая."""
    path = tmp_path / "push.json"
    write_json(path, {"a": 1})
    assert json.loads(path.read_text("utf-8")) == {"a": 1}
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert [p.name for p in tmp_path.iterdir()] == ["push.json"], "временный файл не остался"


def test_each_write_has_its_own_temporary_file(tmp_path, monkeypatch):
    """Служба и канарейка пишут одни файлы: с общим «*.tmp» одна усекала бы
    то, что другая переименовывает. Две записи, вклинившиеся друг в друга,
    обе доходят целыми."""
    path = tmp_path / "snapshot.json"
    real = atomic.os.replace
    first_ready, second_done = threading.Event(), threading.Event()
    names = []

    def slow_replace(src, dst):
        names.append(src)
        if len(names) == 1:
            first_ready.set()
            second_done.wait(5)
        real(src, dst)

    monkeypatch.setattr(atomic.os, "replace", slow_replace)
    one = threading.Thread(target=write_json, args=(path, {"who": "служба"}))
    one.start()
    first_ready.wait(5)
    write_json(path, {"who": "канарейка"})
    second_done.set()
    one.join(5)
    assert len(set(names)) == 2, "у двух записей — два временных файла"
    assert json.loads(path.read_text("utf-8")) == {"who": "служба"}
