"""Локальный HTTP-вход Rust и совместимость ответов с Python."""
import base64
import datetime as dt
import gzip
import io
import json
import os
import socket
import subprocess
import time
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from PIL import Image

from whensclass.api import routes
from whensclass.api.etag import etag_for
from whensclass.config import settings
from whensclass.domain.models import GroupRef, Lesson, SheetPlace, Snapshot
from whensclass.main import NegotiatedGZip
from whensclass.service.bells import WINTER_BREAK_END
from whensclass.service.calendar import CalendarSource
from whensclass.service.refresher import Refresher
from whensclass.storage.atomic import write_json
from whensclass.storage.snapshot_store import SnapshotStore


def _compare_read_routes(api, directory, doc, retakes, monkeypatch):
    """Клиент с кэшем Python должен получить от Rust тот же ответ или 304."""
    monkeypatch.setattr(settings, "min_build", 11)
    monkeypatch.setattr(settings, "state_dir", str(directory))
    app = FastAPI()
    app.include_router(routes.router)
    app.add_middleware(NegotiatedGZip, minimum_size=500)
    app.state.retakes = SimpleNamespace(payload=retakes)
    app.state.refresher = None
    app.state.store = SnapshotStore(directory / "python")
    groups = [GroupRef(**g) for g in doc["snapshot"]["groups"]]
    dates = [dt.date.fromisoformat(value) for value in doc["snapshot"]["dates"]]
    app.state.store.put(Snapshot("лист", groups=groups, dates=dates), dt.datetime.fromisoformat(doc["generated"]))
    with TestClient(app, base_url="http://test") as python:
        for version in ("v1", "v2"):
            for path in ("app?channel=tested", "groups", "retakes"):
                url = f"/{version}/{path}"
                for encoding in ("gzip", "gzip;q=0"):
                    headers = {"Accept-Encoding": encoding}
                    expected = python.get(url, headers=headers)
                    result = api.get(url, headers=headers)
                    assert expected.status_code == result.status_code == 200
                    assert result.content == expected.content
                    for field in ("etag", "content-encoding", "cache-control", "content-type"):
                        assert result.headers.get(field) == expected.headers.get(field)
                    head = api.head(url, headers=headers)
                    assert head.status_code == 200 and not head.content
                    assert head.headers["etag"] == expected.headers["etag"]
                    cached = api.get(url, headers={"If-None-Match": expected.headers["etag"]})
                    assert cached.status_code == 304 and not cached.content
                old = {"X-App-Build": "10"}
                refused = api.get(url, headers=old)
                expected = python.get(url, headers=old)
                assert refused.status_code == expected.status_code == (200 if path.startswith("app") else 426)
                assert refused.json() == expected.json()


def test_native_service_uses_systemd_socket_and_reopens_state(tmp_path, rust_binary):
    endpoint = "https://web.push.apple.com/test"
    env = {"WHENSCLASS_FREEZE": "1", "WHENSCLASS_VAPID_KEY": base64.urlsafe_b64encode((1).to_bytes(32, "big")).decode()}
    snapshot = {"generated": "2026-12-13T01:00:00Z", "snapshot": {
        "sheet_title": "Группы", "groups": [{"name": "А", "id": "a", "column": 2}],
        "dates": ["2026-12-14"], "schedule": {"a": {}}}}
    (tmp_path / "snapshot.prev.json").write_text(json.dumps(snapshot))
    (tmp_path / "snapshot.json").write_text("{")
    state = tmp_path / "push.json"
    retained = {"endpoint": "https://web.push.apple.com/other", "kind": "group", "id": "a", "future_field": True}
    state.write_text(json.dumps({"subs": [retained]}))
    path = str(tmp_path / "owner.sock")
    with socket.socket(socket.AF_UNIX) as listener, httpx.Client(
            base_url="http://local", transport=httpx.HTTPTransport(uds=path), timeout=5) as api:
        listener.bind(path)
        listener.listen()
        fd = listener.fileno()
        # dash в Ubuntu не принимает многозначный номер дескриптора после <&.
        command = ["/bin/bash", "-c", f'exec 3<&{fd}; export LISTEN_PID=$$ LISTEN_FDS=1; exec "$@"',
                   "listener", rust_binary, "--serve", "systemd", tmp_path]
        for first in (True, False):
            with subprocess.Popen(command, pass_fds=(fd,), env=env) as owner:
                try:
                    assert api.get("/healthz").status_code == 503
                    assert api.get("/v2/meta").json()["status"] == "stale"
                    assert api.get("/v1/groups").status_code == 200
                    if first:
                        other = subprocess.run([rust_binary, "--serve", tmp_path / "other.sock", tmp_path],
                                               check=False, timeout=4, env=env, capture_output=True)
                        assert other.returncode and "уже запущена" in other.stderr.decode()
                        keys = {"auth": base64.urlsafe_b64encode(bytes(16)).decode(),
                                "p256dh": api.get("/v2/push/key").json()["key"]}
                        body = {"endpoint": endpoint, "keys": keys, "kind": "group", "id": "a", "changes": True}
                        for version in ("v1", "v2"):
                            assert api.post(f"/{version}/push/subscribe", json=body).status_code == 204
                        assert len(json.loads(state.read_text())["subs"]) == 2
                        assert state.stat().st_mode & 0o777 == 0o600
                    else:
                        assert api.post("/v2/push/remove", json={"endpoint": endpoint}).status_code == 204
                        assert json.loads(state.read_text())["subs"] == [retained]
                finally:
                    owner.terminate()
                    owner.wait(timeout=5)


def test_native_http_and_existing_subscriptions(tmp_path, monkeypatch, rust_binary):
    socket = tmp_path / "api.sock"
    state = tmp_path / "push.json"
    old = "https://fcm.googleapis.com/fcm/send/old"
    fresh = "https://web.push.apple.com/new"
    retained = {"kind": "group", "id": "test", "extras": {"test2": "Тест"}, "ok": True, "gone": True,
                "extras_gone": ["test2"], "future_field": "keep"}
    state.write_text(json.dumps({"subs": [retained | {"endpoint": old}]}))
    fixture_key = base64.urlsafe_b64encode((1).to_bytes(32, "big")).decode().rstrip("=")
    env = os.environ | {"WHENSCLASS_VAPID_KEY": fixture_key, "WHENSCLASS_MIN_BUILD": "11"}
    retakes = {"rows": ["дисциплина"] * 150}
    (tmp_path / "retakes.json").write_text(json.dumps(retakes))
    (tmp_path / "apk").mkdir()
    (tmp_path / "apk/latest-tested.json").write_text(json.dumps({"versionCode": 12, "versionName": "тест", "file": "t.apk"}))
    with subprocess.Popen([rust_binary, "--http", socket, tmp_path], env=env) as worker:
        try:
            for _ in range(100):
                if socket.exists() or worker.poll() is not None:
                    break
                time.sleep(.02)
            with httpx.Client(transport=httpx.HTTPTransport(uds=str(socket)), base_url="http://test") as api:
                assert api.get("/v1/app?channel=tested").json()["url"] == "https://test/download/t.apk"
                assert api.get("/v1/app?channel=missing").status_code == 404
                assert api.get("/v1/retakes", headers={"X-App-Build": "10"}).status_code == 426
                with api.stream("GET", "/v1/retakes", headers={"Accept-Encoding": "gzip"}) as reply:
                    assert json.loads(gzip.decompress(b"".join(reply.iter_raw()))) == retakes
                    tag = reply.headers["etag"]
                cached = api.get("/v1/retakes", headers={"If-None-Match": tag})
                assert cached.status_code == 304 and not cached.content
                assert api.get("/v1/groups").status_code == 503
                snapshot = tmp_path / "snapshot.json"
                doc = {"generated": "2026-12-13T00:00:00Z", "snapshot": {"groups": [{"id": "a", "name": "А"}]}}
                snapshot.write_text(json.dumps(doc))
                response = api.get("/v1/groups")
                assert response.json()["groups"] == doc["snapshot"]["groups"]
                conditional = {"If-None-Match": response.headers["etag"]}
                assert api.get("/v1/groups", headers=conditional).status_code == 304
                doc["snapshot"]["groups"][0]["name"] = "Б"
                replacement = tmp_path / "next.json"
                replacement.write_text(json.dumps(doc))
                replacement.replace(snapshot)
                assert api.get("/v1/groups", headers=conditional).json()["groups"] == doc["snapshot"]["groups"]
                day = dt.datetime.now(ZoneInfo("Asia/Novosibirsk")).date().isoformat()
                v1, v2 = "/v1/schedule/a", "/v2/home/a"
                assert api.get(v1).status_code == 503
                doc["snapshot"].update(
                    dates=[day],
                    groups=[{"id": "a", "name": "Б", "column": 4}],
                    schedule={"a": {day: [
                        {"number": n, "subject": "Основы алгоритмизации и программирования", "teachers": ["Вектор В. В."],
                         "online": False, "cancelled": False} for n in range(1, 7)
                    ]}},
                )
                replacement.write_text(json.dumps(doc))
                replacement.replace(snapshot)
                _compare_read_routes(api, tmp_path, doc, retakes, monkeypatch)
                etags = {}
                for endpoint in (v1, v2):
                    with api.stream("GET", endpoint, headers={"Accept-Encoding": "gzip"}) as reply:
                        assert reply.status_code == 200 and reply.headers["content-encoding"] == "gzip"
                        compressed = b"".join(reply.iter_raw())
                        body = json.loads(gzip.decompress(compressed))
                        schedule = body if endpoint == v1 else body["schedule"]
                        assert schedule["gn"] == "Б" and len(schedule["days"][0]["l"]) == 6
                        etags[endpoint] = reply.headers["etag"]
                        if endpoint == v2:
                            assert len(compressed) <= 14_000
                            rev = body["rev"]
                            assert len(rev) == 24
                    with api.stream("HEAD", endpoint) as reply:
                        assert reply.status_code == 200 and not b"".join(reply.iter_raw())
                    reply = api.get(endpoint, headers={"If-None-Match": etags[endpoint]})
                    assert reply.status_code == 304 and not reply.content
                    assert api.get(endpoint, headers={"X-App-Build": "10"}).status_code == 426
                alias = api.get("/v2/schedule/a", headers={"If-None-Match": etags[v1]})
                assert alias.status_code == 304 and not alias.content
                (tmp_path / "refresh-status.json").write_text(json.dumps({
                    "checked": "2026-12-13T04:05:06Z", "status": "ok", "since": None,
                }))
                teacher = api.get("/v2/home/vektor-v-v", params={"kind": "teacher"}).json()
                assert teacher["meta"]["checked"] == "2026-12-13T04:05:06Z"
                assert teacher["schedule"]["kind"] == "teacher"
                lessons = teacher["schedule"]["days"][0]["l"]
                assert all(row["gr"] == "Б" and row["sn"] == "алгоритмы" for row in lessons)
                assert api.get(v2, headers={"Accept-Encoding": "gzip;q=0, identity;q=0"}).status_code == 406
                assert api.get(v2, params={"rev": rev}).status_code == 200
                assert api.get("/v2/home/unknown").status_code == 404
                doc["generated"] = "2026-12-13T01:00:00Z"
                doc["snapshot"]["groups"][0]["name"] = "В"
                replacement.write_text(json.dumps(doc))
                replacement.replace(snapshot)
                assert api.get(v1, headers={"If-None-Match": etags[v1]}).json()["gn"] == "В"
                assert api.get(v2, params={"rev": rev}).status_code == 409
                for stamp in ("2026-12-13T04:05:06Z", "2026-12-14T04:05:06Z"):
                    prior = api.get(v2).json()["rev"]
                    replacement.write_text(json.dumps({"updated": stamp, "groups": {"a": {day: "practice"}}}))
                    replacement.replace(tmp_path / "calendar.json")
                    assert api.get(v2, params={"rev": prior}).status_code == 409
                    assert api.get(v2).json()["meta"]["calendar"] == stamp
                (tmp_path / "calendar.json").unlink()
                assert "calendar" not in api.get(v2).json()["meta"]
                key = api.get("/v1/push/key").json()["key"]
                move = {"old": old, "endpoint": fresh, "keys": {"p256dh": key, "auth": "AAAAAAAAAAAAAAAAAAAAAA"}}
                assert api.post("/v1/push/move", json=move | {"endpoint": "https://example.org/"}).status_code == 422
                assert api.post("/v1/push/move", json=move).status_code == 204
                assert json.loads(state.read_text())["subs"] == [retained | {"endpoint": fresh, **move["keys"]}]
                assert state.stat().st_mode & 0o777 == 0o600
                assert api.post("/v1/push/move", json=move).status_code == 404
                assert api.post("/v1/push/remove", json={"endpoint": fresh}).status_code == 204
                assert json.loads(state.read_text()) == {"subs": []}
                state.write_text("{")
                assert api.post("/v1/push/remove", json={"endpoint": fresh}).status_code == 503
                assert state.read_text() == "{"
        finally:
            worker.terminate()

@pytest.fixture
def native(tmp_path, rust_binary, monkeypatch):
    socket = tmp_path / "read.sock"
    monkeypatch.setattr(settings, "state_dir", str(tmp_path))
    monkeypatch.setattr(settings, "min_build", 11)
    monkeypatch.setattr(settings, "quiet_groups", ("q",))
    env = os.environ | {"WHENSCLASS_MIN_BUILD": "11", "WHENSCLASS_QUIET_GROUPS": '["q"]'}
    with subprocess.Popen([rust_binary, "--http", socket, tmp_path], env=env) as worker:
        try:
            for _ in range(150):
                if socket.exists() or worker.poll() is not None:
                    break
                time.sleep(.02)
            with httpx.Client(transport=httpx.HTTPTransport(uds=str(socket)), base_url="http://test") as api:
                yield api
        finally:
            worker.terminate()


def _same(api, python, url, status=200):
    for encoding in ("gzip", "gzip;q=0"):
        headers = {"Accept-Encoding": encoding}
        expected = python.get(url, headers=headers)
        actual = api.get(url, headers=headers)
        assert expected.status_code == actual.status_code == status, url
        assert actual.json() == expected.json(), url
        for key in ("etag", "content-type", "cache-control", "content-encoding"):
            assert actual.headers.get(key) == expected.headers.get(key), (url, key)
        if "etag" in expected.headers:
            assert actual.content == expected.content, url
            cached = api.get(url, headers={"If-None-Match": expected.headers["etag"]})
            assert cached.status_code == 304 and not cached.content
        head = api.head(url, headers=headers)
        assert head.status_code == status and not head.content
        assert head.headers.get("etag") == expected.headers.get("etag")


def _published(tmp_path):
    app = FastAPI()
    app.include_router(routes.router)
    app.add_middleware(NegotiatedGZip, minimum_size=500)
    store = app.state.store = SnapshotStore(tmp_path)
    app.state.refresher = Refresher(store, tmp_path)
    return app


@pytest.mark.parametrize(("today", "empty_status"), [
    (WINTER_BREAK_END, 200),
    (WINTER_BREAK_END + dt.timedelta(days=1), 404),
])
def test_day_image_rotation(tmp_path, native, today, empty_status):
    app = _published(tmp_path)
    app.state.calendar = CalendarSource(tmp_path)
    store = app.state.store
    now = dt.datetime.now(dt.UTC)
    url = f"/v2/day-image/test/{today}.png"
    assert native.get(url).status_code == 503
    group = GroupRef("ТЕСТ-101", "test", 4)
    day = [Lesson(1, "Алгебра", teachers=("Кварц А. Б.",), room="123"),
           Lesson(2, "Химия", room="онлайн", cancelled=True),
           Lesson(7, "Основы программирования", online=True, room="222")]
    snapshot = Snapshot("Учебный лист", dates=[today], groups=[group], schedule={"test": {today: day}})
    store.put(snapshot, now)
    assert native.get(url.replace("/test/", "/missing/")).status_code == 404
    assert native.get(url.replace(str(today), "2026-02-31")).status_code == 404
    first = native.get(url)
    assert first.status_code == 200 and first.headers["content-type"] == "image/png"
    assert first.headers["etag"] == etag_for(first.content)
    assert first.headers["cache-control"] == "public, no-cache"
    image = Image.open(io.BytesIO(first.content))
    with TestClient(app) as python:
        reference = Image.open(io.BytesIO(python.get(url).content))
        assert image.size == reference.size
    assert image.width == 1080 and image.getpixel((0, 0)) == (0, 0, 0)
    assert image.getpixel((100, 265)) == (20, 20, 20)
    assert image.crop((64, 48, 1016, 122)).getextrema()[0][1] > 200
    legacy = url.replace("/v2/", "/v1/")
    head = native.head(legacy)
    assert not head.content and int(head.headers["content-length"]) == len(first.content)
    conditional = {"If-None-Match": first.headers["etag"]}
    assert native.get(legacy, headers=conditional).status_code == 304
    snapshot.bells = {today: {"1": ["08:20", "09:50"]}}
    store.put(snapshot, now)
    if today > WINTER_BREAK_END:
        # Явное время совпадает с обычным, картинка осталась прежней.
        assert native.get(url, headers=conditional).status_code == 304
    else:
        assert native.get(url, headers=conditional).status_code == 200
    snapshot.bells[today]["1"] = ["08:20", "09:20"]
    store.put(snapshot, now)
    assert native.get(url, headers=conditional).status_code == 200
    snapshot.schedule["test"][today] = []
    store.put(snapshot, now)
    # Каникулы известны по календарю даже до публикации пар.
    with TestClient(app) as python:
        assert native.get(url).status_code == python.get(url).status_code == empty_status
    # День внутри опубликованного расписания может быть пустым.
    tomorrow = today + dt.timedelta(days=1)
    snapshot.dates.append(tomorrow)
    snapshot.schedule["test"][tomorrow] = day
    store.put(snapshot, now)
    empty = native.get(url, headers=conditional)
    assert empty.status_code == 200
    assert Image.open(io.BytesIO(empty.content)).height < 500
    snapshot.unread = {"test": {today: False}}
    store.put(snapshot, now)
    assert native.get(url).status_code == 404


@pytest.mark.parametrize("section", ["exams", "retakes"])
def test_assessment_reload_and_recovery(tmp_path, native, section):
    file = tmp_path / f"{section}.json"
    first = {"rows": ["Алгебра"] * 100}
    second = {"rows": ["История"] * 100}
    write_json(file, first)
    v1, v2 = f"/v1/{section}", f"/v2/{section}"
    original = native.get(v1, headers={"Accept-Encoding": "identity"})
    assert original.json() == first and "content-encoding" not in original.headers
    conditional = {"If-None-Match": original.headers["etag"]}
    assert native.head(v2, headers=conditional).status_code == 304
    compressed = native.get(v2, headers={"Accept-Encoding": "gzip"})
    assert compressed.headers["content-encoding"] == "gzip"
    assert compressed.content == original.content
    assert compressed.headers["etag"] == original.headers["etag"]

    # Новая версия того же размера должна заменить обе формы ответа.
    write_json(file, second)
    changed = native.get(v2, headers=conditional | {"Accept-Encoding": "gzip"})
    assert changed.status_code == 200 and changed.json() == second
    assert changed.headers["etag"] != original.headers["etag"]
    assert native.get(v1, headers={"Accept-Encoding": "gzip;q=0"}).content == changed.content
    conditional = {"If-None-Match": changed.headers["etag"]}
    assert native.get(v1, headers=conditional).status_code == 304
    assert native.get(v2, headers=conditional | {"X-App-Build": "10"}).status_code == 426

    for bad in ("{", "[]"):
        file.write_text(bad)
        assert native.get(v1, headers=conditional).status_code == 503
    file.unlink()
    assert native.get(v2, headers=conditional).status_code == 503
    write_json(file, {"rows": []})
    empty = native.get(v2, headers=conditional)
    assert empty.json() == {"rows": []} and "content-encoding" not in empty.headers


def test_conditional_headers_and_small_gzip(tmp_path, native):
    day = dt.datetime.now(ZoneInfo("Asia/Novosibirsk")).date()
    store = SnapshotStore(tmp_path)
    sample = Snapshot("Группы", groups=[GroupRef("А", "a", 2)], dates=[day], schedule={"a": {day: []}})
    store.put(sample, dt.datetime.now(dt.UTC))
    write_json(tmp_path / "exams.json", {"v": 1, "rows": []})
    for path in ("/v1/schedule/a", "/v2/exams", "/v2/home/a"):
        headers = {"Accept-Encoding": "gzip, identity;q=0"}
        first = native.get(path, headers=headers)
        assert first.status_code == 200 and first.headers["content-encoding"] == "gzip"
        tag = first.headers["etag"].removeprefix("W/")
        cached = native.get(path, headers=[*headers.items(), ("If-None-Match", '"old"'), ("If-None-Match", tag)])
        assert cached.status_code == 304 and not cached.content
        for key in ("etag", "vary", "cache-control"):
            assert cached.headers[key] == first.headers[key]
        assert native.get(path, headers={"Accept-Encoding": "*;q=0"}).status_code == 406
        plain = native.get(path, headers={"Accept-Encoding": "identity, gzip;q=0.1"})
        assert plain.status_code == 200 and plain.headers.get("content-encoding", "identity") == "identity"


def test_snapshot_fallback_and_recovery(tmp_path, native):
    day = "2027-01-11"
    snapshot = {"generated": "2027-01-10T00:00:00Z", "snapshot": {
        "sheet_title": "Группы", "groups": [{"name": "А", "id": "a", "column": 2}],
        "dates": [day], "schedule": {"a": {}}}}
    write_json(tmp_path / "snapshot.prev.json", snapshot)
    store = SnapshotStore(tmp_path)
    with pytest.raises(OSError):
        store.put(Snapshot("лист", groups=[GroupRef("Б", "b", 2)]), dt.datetime.now(dt.UTC))
    assert store.load() and store.snapshot.groups[0].id == "a"
    primary = tmp_path / "snapshot.json"
    status = tmp_path / "refresh-status.json"
    write_json(status, {"status": "ok"})
    write_json(primary, dict(snapshot, snapshot=dict(snapshot["snapshot"], dates=[],
               groups=[{"name": "Б", "id": "b", "column": 2}])))
    for version in ("v1", "v2"):
        assert native.get(f"/{version}/groups").json()["groups"] == [{"id": "a", "name": "А"}]
        assert native.get(f"/{version}/meta").json()["status"] == "stale"
    assert native.get("/v2/home/a?from=" + day).json()["meta"]["status"] == "stale"
    assert native.get("/healthz").status_code == 503
    write_json(primary, snapshot)
    assert native.get("/v2/meta").json()["status"] == "ok"
    write_json(status, {"status": "ok", "since": "2020-01-01T00:00:00Z"})
    assert native.get("/v2/meta").json()["status"] == "stale"
    status.rename(tmp_path / "refresh-status.failed")
    assert native.get("/v2/meta").json()["status"] == "stale"
    write_json(status, {"status": "ok"})
    assert native.get("/v2/meta").json()["status"] == "ok"


def test_read_parity_and_rotation(tmp_path, native):
    app = _published(tmp_path)
    store, update = app.state.store, app.state.refresher
    now = dt.datetime.now(dt.UTC)
    today = now.astimezone(ZoneInfo("Asia/Novosibirsk")).date()
    tomorrow = today + dt.timedelta(days=1)
    group = [Lesson(1, "Алгебра", teachers=("Вектор В. В.",), room="300а"),
             Lesson(2, "Алгебра", teachers=("Вектор В. В.",), room="300А"),
             Lesson(3, "Спорт", room="55/1"), Lesson(4, "Спорт", room="55/1", cancelled=True),
             Lesson(5, "Химия", room="Восход   123"), Lesson(6, "Химия", room="Восход 123"),
             Lesson(7, "Онлайн", online=True, room="222")]
    snapshot = Snapshot("Учебный лист", dates=[today, tomorrow],
                        groups=[GroupRef("А", "a", 4), GroupRef("А/1", "a1", 6),
                                GroupRef("Б", "b", 8), GroupRef("В", "q", 10)],
                        places={today: SheetPlace("123", 8)}, bells={today: {"1": ["08:20", "09:50"]}},
                        schedule={"a": {today: group}, "a1": {today: group}, "q": {today: group[:1]},
                                  "b": {today: [Lesson(1, "Химия", teachers=("Скаляр Т. В.",), room="300А")]}})
    with TestClient(app, base_url="http://test") as python:
        for path in ("teachers", "rooms", "teacher/missing", "meta", "exams"):
            _same(native, python, f"/v2/{path}", 503)
        _same(native, python, "/healthz", 503)
        store.put(snapshot, now)
        update.status, update.checked_at = "ok", now
        update._publish_refresh_status()
        exams = {"v": 1, "rows": [{"name": "Экзамен"}] * 50}
        app.state.exams = SimpleNamespace(payload=exams)
        write_json(tmp_path / "exams.json", exams)
        stamp = now.isoformat(timespec="seconds")
        write_json(tmp_path / "calendar.json", {"updated": stamp})
        app.state.calendar = CalendarSource(tmp_path)
        write_json(tmp_path / "notice.json", {"text": "Перемена", "until": (now + dt.timedelta(hours=1)).isoformat()})
        for version in ("v1", "v2"):
            for path in ("meta", "exams", "teachers", "teacher/vektor-v-v?days=14", "rooms", f"rooms?date={today}"):
                url = f"/{version}/{path}"
                _same(native, python, url)
                assert native.get(url, headers={"X-App-Build": "10"}).status_code == 426
            _same(native, python, f"/{version}/teacher/missing", 404)
            _same(native, python, f"/{version}/rooms?date={tomorrow}", 404)
            _same(native, python, f"/{version}/rooms?date=oops", 400)
        _same(native, python, "/healthz")
        for micros in (0, 786000, 786001):
            until = (now + dt.timedelta(hours=1)).replace(microsecond=micros)
            write_json(tmp_path / "notice.json", {"text": "Перемена", "until": until.isoformat()})
            _same(native, python, "/v2/meta")
        notice = {"text": "Перемена", "until": until.isoformat(), "id": "break", "md": "**Перемена**"}
        write_json(tmp_path / "notice.json", notice)
        for url in ("/v1/meta", "/v2/meta", "/v2/home/a", "/v2/home/vektor-v-v?kind=teacher"):
            _same(native, python, url)
            assert native.get(url).json()["notice"] == notice
        write_json(tmp_path / "notice.json", dict(notice, id=1, md="x" * 481))
        _same(native, python, "/v2/meta")
        assert native.get("/v2/meta").json()["notice"] == {"text": "Перемена", "until": until.isoformat()}
        previous = native.get("/v2/teachers")
        snapshot.unread_since = now
        for gid, status in (("q", 200), ("a", 503)):
            snapshot.unread = {gid: {today: True}}
            store.put(snapshot, now + dt.timedelta(seconds=1))
            _same(native, python, "/healthz", status)
            for path in ("meta", "rooms", "teacher/vektor-v-v", "teacher/vektor-v-v?marks=1"):
                _same(native, python, f"/v2/{path}")
        assert native.get("/v2/teachers", headers={"If-None-Match": previous.headers["etag"]}).status_code == 200
        update.status, update.last_error, update.failing_since = "stale", "лист недоступен", now
        update._publish_refresh_status()
        (tmp_path / "college-editing").touch()
        _same(native, python, "/healthz", 503)
        _same(native, python, "/v1/meta")
        (tmp_path / "snapshot.json").write_text("{")
        assert store.load()
        _same(native, python, "/v2/meta")
        _same(native, python, "/v2/rooms")
