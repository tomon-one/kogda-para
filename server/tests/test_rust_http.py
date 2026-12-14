"""Проверка локального HTTP-входа Rust без запуска Python-службы."""
import base64
import datetime as dt
import gzip
import json
import os
import subprocess
import time
from pathlib import Path
from zoneinfo import ZoneInfo

import httpx
import pytest


def test_native_http_and_existing_subscriptions(tmp_path):
    binary = Path(os.getenv("WHENSCLASS_TEST_SCHEDULE_BIN", "server/rust-parser/target/release/whensclass-parser")).resolve()
    if not binary.is_file():
        pytest.skip("нужна release-сборка Rust")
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
    with subprocess.Popen([binary, "--http", socket, tmp_path], env=env) as worker:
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
