"""Интеграция профиля nginx с njs и Rust. Пути бинарников задаёт локальный стенд."""
import base64
import contextlib
import datetime as dt
import json
import os
import re
import socket
import subprocess
import threading
import time
from pathlib import Path
from zoneinfo import ZoneInfo

import httpx
import pytest
import uvicorn
from fastapi import FastAPI, Request

from whensclass.api import attestation

ROOT = Path(__file__).resolve().parents[2]
SAME = {"Sec-Fetch-Site": "same-origin"}
CROSS = {"Sec-Fetch-Site": "cross-site"}
API = {"Host": "api.kogda-para-nsk.ru"}
SITE = API | {"Origin": "https://kogda-para-nsk.ru", "Sec-Fetch-Site": "same-site"}


@pytest.fixture
def native_server(tmp_path, rust_binary, request):
    env = os.environ | {"WHENSCLASS_VAPID_KEY": base64.urlsafe_b64encode((1).to_bytes(32, "big")).decode()}
    for name in ("VERIFIER", "MAIN", "SIGNER_SHA256"):
        env.pop(f"WHENSCLASS_ATTESTATION_{name}", None)
    if getattr(request, "param", False):
        env["WHENSCLASS_ATTESTATION_VERIFIER"] = str(tmp_path / "verifier")
        env["WHENSCLASS_ATTESTATION_SIGNER_SHA256"] = "a" * 64
    with subprocess.Popen([rust_binary, "--http", tmp_path / "rs.sock", tmp_path], env=env) as rust:
        try:
            yield rust
        finally:
            rust.terminate()


@pytest.fixture
def edge(tmp_path, request, native_server, rust_binary):
    nginx, njs = (os.getenv(k) for k in ("WHENSCLASS_TEST_NGINX", "WHENSCLASS_TEST_NJS"))
    if not nginx or not njs:
        pytest.skip("нужны nginx и ngx_http_js_module")
    mode = getattr(request, "param", None)
    count = 192 if mode in ("campus", "windows", "limited") else 0
    groups = [{"id": "a", "name": "А", "column": 4}]
    groups.extend({"id": f"demo{i}", "name": f"Б-{i}", "column": 7 + 3*i} for i in range(count))
    (tmp_path / "snapshot.json").write_text(json.dumps({
        "generated": "2026-12-13T00:00:00Z", "snapshot": {
            "dates": [dt.datetime.now(ZoneInfo("Asia/Novosibirsk")).date().isoformat()], "groups": groups,
            "schedule": {g["id"]: {} for g in groups},
        },
    }))
    (tmp_path / "apk").mkdir()
    (tmp_path / "apk/latest.json").write_text(json.dumps({"versionCode": 12, "versionName": "тест", "file": "a.apk"}))
    (tmp_path / "exams.json").write_text(json.dumps({"v": 1, "rows": []}))
    (tmp_path / "retakes.json").write_text(json.dumps({"rows": ["Предмет"] * 100}))
    app = FastAPI()
    app.include_router(attestation.router)

    @app.post("/v2/push/remove")
    async def remove(request: Request):
        return ["python", request.headers.get("cookie")]

    @app.get("/v1/python")
    @app.get("/v2/python")
    @app.get("/v1/app")
    @app.get("/v2/app")
    @app.get("/v1/meta")
    @app.get("/v2/meta")
    async def meta(request: Request):
        path = request.url.path
        if request.url.query:
            path += "?" + request.url.query
        return [path, request.headers.get("cookie")]

    with socket.socket() as reserve:
        reserve.bind(("127.0.0.1", 0))
        port = reserve.getsockname()[1]
    with contextlib.ExitStack() as stack:
        if getattr(request, "param", None) == "native":
            env = {"WHENSCLASS_FREEZE": "1", "WHENSCLASS_VAPID_KEY": base64.urlsafe_b64encode((1).to_bytes(32, "big")).decode()}
            owner = stack.enter_context(subprocess.Popen(
                [rust_binary, "--serve", tmp_path / "py.sock", tmp_path], env=env))
            stack.callback(owner.terminate)
        else:
            upstream = uvicorn.Server(uvicorn.Config(app, uds=str(tmp_path / "py.sock"), access_log=False))
            thread = threading.Thread(target=upstream.run, daemon=True)
            thread.start()
            stack.callback(thread.join, 5)
            stack.callback(setattr, upstream, "should_exit", True)
        subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "1",
                        "-subj", "/CN=localhost", "-keyout", tmp_path / "privkey.pem",
                        "-out", tmp_path / "fullchain.pem"], check=True, stderr=subprocess.DEVNULL)
        site = (ROOT / "server/deploy/whensclass.conf").read_text()
        # Внешние адреса, файлы и сокеты подменяются локальными. Правила запросов остаются штатными.
        first, servers = site.split("server {", 1)
        _, https = servers.split("server {", 1)
        retired = 'if ($uri ~ "^/v1(?!/app$)(/|$)") { return 410; }' if getattr(request, "param", False) is True else ""
        site = first + "server {" + retired + https
        deploy = ROOT / "server/deploy"
        # Уменьшаем только ёмкость и скорость восстановления проверяемых зон.
        bursts = {
            "reserve": {"guest": 3, "unsigned": 5, "campus": 7},
            "reserve-peak": {"guest_peak": 3, "unsigned_read_peak": 5, "read_peak": 7},
            "checks": {"unsigned_content": 3, "content": 5, "unsigned": 7, "campus": 9},
            "catalogs": {"catalogs_peak": 3, "secondary": 10},
            "primary": {"unsigned_primary": 3, "primary": 5,
                        "unsigned_content": 6, "content": 9},
        }
        for name, burst in bursts.get(mode, {}).items():
            site = re.sub(rf"(zone=whensclass_{name}:\w+ rate=)\d+r/s;", r"\g<1>1r/m;", site)
            site = re.sub(rf"(limit_req zone=whensclass_{name} burst=)\d+", rf"\g<1>{burst}", site)
        if mode == "catalogs":
            site = re.sub(r"(zone=whensclass_read_peak:\w+ rate=)\d+r/s;", r"\g<1>10r/s;", site)
            site = re.sub(r"(limit_req zone=whensclass_read_peak burst=\d+ delay=)\d+", r"\g<1>5", site)
        if mode == "limited":
            site = site.replace("limit_req zone=whensclass_campus",
                                "limit_req zone=whensclass_bulk burst=3 nodelay; limit_req zone=whensclass_campus")
        if mode in ("windows", "limited"):
            # Время меняется только в тестовом модуле.
            (tmp_path / "api-session.js").write_text(f"""
                import session from '{deploy}/api-session.js';
                function clock(r) {{
                    const time = r.headersIn['X-Test-Time'];
                    if (time) Date.now = () => Number(time);
                }}
                function sessionId(r) {{
                    clock(r);
                    return session.sessionId(r);
                }}
                function bulkKey(r) {{
                    clock(r);
                    return session.bulkKey(r);
                }}
                function respond(r) {{
                    clock(r);
                    session.respond(r);
                }}
                async function androidId(r) {{
                    clock(r);
                    await session.androidId(r);
                }}
                function issueAndroid(r) {{
                    clock(r);
                    session.issueAndroid(r);
                }}
                export default {{respond, bulkKey, sessionId, androidId, issueAndroid, busyIp: session.busyIp}};
            """)
            deploy = tmp_path
        for before, after in [
            ("77.91.112.39:443", f"127.0.0.1:{port}"),
            ("/opt/whensclass/server/deploy", str(deploy)),
            ("/opt/whensclass/site/main", str(ROOT / "web")),
            ("/etc/letsencrypt/live/kogda-para-nsk.ru", str(tmp_path)),
            ("/etc/letsencrypt/live/api.kogda-para-nsk.ru", str(tmp_path)),
            ("/var/log/nginx/", str(tmp_path) + "/"),
            ("/run/whensclass/api.sock", str(tmp_path / "py.sock")),
            ("/run/whensclass-rust-api/api.sock", str(tmp_path / "rs.sock")),
        ]:
            site = site.replace(before, after)
        paths = " ".join(f"{kind}_temp_path {tmp_path}/{kind};"
                         for kind in ("client_body", "proxy", "fastcgi", "uwsgi", "scgi"))
        config = tmp_path / "nginx.conf"
        config.write_text(f"load_module {njs}; worker_processes 2; pid {tmp_path}/pid; "
                          f"error_log stderr warn; events {{ worker_connections 512; }} "
                          f"http {{ types {{ application/javascript js; text/html html; }} {paths} {site} }}")
        command = [nginx, "-p", str(tmp_path), "-c", str(config), "-e", "stderr"]
        subprocess.run(command + ["-t"], check=True)
        proc = subprocess.Popen(command + ["-g", "daemon off;"])
        stack.callback(proc.wait)
        stack.callback(proc.terminate)
        base = f"https://127.0.0.1:{port}"
        with httpx.Client(base_url=base, verify=False, trust_env=False) as api:
            for _ in range(150):
                if proc.poll() is not None or native_server.poll() is not None:
                    pytest.fail("Локальная служба завершилась при старте")
                try:
                    if (tmp_path / "py.sock").exists() and (tmp_path / "rs.sock").exists() and api.get("/").status_code == 200:
                        break
                except httpx.ConnectError:
                    pass
                time.sleep(.02)
            else:
                pytest.fail("Стенд не запустился")
            yield api


def test_browser_session_and_native_client(edge):
    assert edge.get("/", headers=CROSS).status_code == 200
    for path in ("/v1/meta", "/v1/schedule/a", "/v2/meta", "/v2/schedule/a", "/v2/home/a", "/v2/push/key"):
        assert edge.get(path, headers=CROSS).status_code == 403
    for version in ("v1", "v2"):
        assert edge.post(f"/{version}/push/subscribe", headers=CROSS).status_code == 403
    native = edge.get("/v2/home/a")
    assert native.status_code == 200 and "set-cookie" not in native.headers
    assert "access-control-allow-origin" not in native.headers
    assert {"accept-encoding", "sec-fetch-site"} <= {v.strip().lower() for v in native.headers["vary"].split(",")}
    conditional = {"If-None-Match": native.headers["etag"]}
    first = edge.get("/v2/home/a", headers=SAME | conditional)
    assert first.status_code == 304 and not first.content
    assert {"secure", "httponly", "samesite=strict", "max-age=1800", "path=/"} <= {
        s.strip().lower() for s in first.headers["set-cookie"].split(";")[1:]}
    assert first.headers["cache-control"] == "private, no-store"
    name = "__Host-wc-session"
    token = edge.cookies.get(name)
    assert token
    response = edge.get("/v1/python?check=1", headers=SAME)
    assert response.json() == ["/v1/python?check=1", None] and "set-cookie" not in response.headers
    legacy = edge.get("/v1/schedule/a", headers=SAME)
    assert legacy.json()["g"] == "a"
    assert edge.get("/v2/schedule/a", headers=SAME | {"If-None-Match": legacy.headers["etag"]}).status_code == 304
    assert edge.get("/v2/python", headers=SAME).json() == ["/v2/python", None]
    assert edge.get("/v2/home/a", headers=SAME).json()["schedule"]["g"] == "a"
    edge.cookies.clear()
    response = edge.get("/v1/meta", headers=SAME | {"Cookie": name + "=" + token[:-2] + "xx"})
    assert response.status_code == 200 and edge.cookies.get(name) != token
    statuses = [edge.get("/v1/meta", headers=SAME).status_code for _ in range(75)]
    assert 429 in statuses and 200 in statuses
    # У другого браузера на том же IP осталась своя квота.
    edge.cookies.clear()
    other = edge.get("/v1/meta", headers=SAME)
    assert other.status_code == 200 and name in edge.cookies
    edge.cookies.clear()
    assert edge.get("/v1/meta").status_code == 200


def test_api_host_allows_the_site_and_keeps_downloads_on_main(edge):
    host = API
    origin = "https://kogda-para-nsk.ru"
    site = SITE
    for path in ("/", "/v1/meta", "/download/latest.apk", "/healthz"):
        assert edge.get(path, headers=host).status_code == 404
    app = edge.get("/v2/app", headers=host)
    assert app.json()["url"] == origin + "/download/a.apk"
    assert "set-cookie" not in app.headers and "access-control-allow-origin" not in app.headers
    pre = edge.options("/v2/push/subscribe", headers=site | {"Access-Control-Request-Method": "POST"})
    assert pre.status_code == 204 and pre.headers["access-control-allow-origin"] == origin
    assert pre.headers["access-control-allow-credentials"] == "true"
    response = edge.get("/v2/home/a", headers=site)
    assert response.status_code == 200 and response.headers["access-control-allow-origin"] == origin
    assert "__Host-wc-session=" in response.headers["set-cookie"]
    assert "no-store" in response.headers["cache-control"]
    assert "set-cookie" not in edge.get("/v2/home/a", headers=site).headers
    assert edge.get("/v2/meta", headers=site | CROSS).status_code == 403
    for origin in ("null", "https://other.kogda-para-nsk.ru", "https://kogda-para-nsk.ru.example"):
        denied = edge.get("/v2/meta", headers=site | {"Origin": origin})
        assert denied.status_code == 403 and "access-control-allow-origin" not in denied.headers
    statuses = [edge.get("/v2/meta", headers=site).status_code for _ in range(75)]
    assert 429 in statuses and 200 in statuses
    edge.cookies.clear()
    assert edge.get("/v2/meta", headers=site).status_code == 200


@pytest.mark.parametrize("edge", ["campus"], indirect=True)
def test_distinct_schedules_are_observed_without_blocking(edge, tmp_path):
    log = tmp_path / "whensclass.access.log"
    # Не разделять серию на два пятиминутных окна.
    remaining = 300 - time.time() % 300
    if remaining < 2:
        time.sleep(remaining)
    assert edge.get("/v2/meta", headers=SITE).status_code == 200
    for i in range(25):
        assert edge.get(f"/v2/home/demo{i}", headers=SITE).status_code == 200
    assert edge.get("/v2/schedule/demo0?days=14", headers=SITE).status_code == 200
    edge.cookies.clear()
    assert edge.get("/v2/meta", headers=SITE).status_code == 200
    assert edge.get("/v2/schedule/demo1", headers=SITE).status_code == 200
    edge.cookies.clear()
    for i in range(97):
        assert edge.get(f"/v2/schedule/demo{i}", headers=API).status_code == 200
    assert edge.get("/v1/schedule/demo0").status_code == 200
    assert edge.get("/v2/app", headers=API).status_code == 200
    content = log.read_text()
    assert all(value not in content for value in ("demo", "__Host-wc", "X-WhensClass-Quota"))
    assert all(len(line.split()) == 9 for line in content.splitlines())
    assert [line.split()[-2] for line in content.splitlines()].count("issued") == 2
    labels = [line.split()[-1] for line in content.splitlines() if line.split()[-1] != "-"]
    assert labels == (["web-new"] * 24 + ["web-over", "web-repeat", "web-new"] +
                      ["guest-new"] * 96 + ["guest-over", "guest-repeat"])


def logged_v2_reads(log, requested):
    # nginx может дописать журнал уже после получения ответа клиентом.
    deadline = time.monotonic() + 1
    while True:
        content = log.read_text()
        rows = [line for line in content.splitlines() if " GET /v2/" in line]
        if content.endswith("\n") and len(rows) == requested:
            return rows
        if time.monotonic() >= deadline:
            pytest.fail(f"Ожидалось {requested} чтений API в журнале, найдено {len(rows)}")
        time.sleep(0.005)


@pytest.mark.parametrize("edge", ["windows"], indirect=True)
@pytest.mark.parametrize("first,second,expected", [
    (25, 0, "guest-over"), (0, 25, "guest-over"), (24, 24, "guest-bulk"),
])
def test_guest_bulk_needs_two_windows_with_few_repeats(edge, tmp_path, first, second, expected):
    log = tmp_path / "whensclass.access.log"
    requested = 0

    def series(window, repeats=0):
        nonlocal requested
        headers = API | {"X-Test-Time": str(300000 * window)}
        for i in [0] * repeats + list(range(97)):
            assert edge.get(f"/v2/home/demo{i}", headers=headers).status_code == 200
            requested += 1
        return logged_v2_reads(log, requested)[-1].split()[-1]

    assert series(1, first) == "guest-over"
    assert series(2, second) == expected
    assert series(4) == "guest-over"


@pytest.mark.parametrize("edge", ["windows"], indirect=True)
def test_bulk_signal_belongs_to_one_browser(edge, tmp_path):
    log = tmp_path / "whensclass.access.log"
    now = int(time.time() * 1000)
    site = SITE | {"X-Test-Time": str(now)}
    assert edge.get("/v2/meta", headers=site).status_code == 200
    for label in ("web-over", "web-bulk"):
        for i in range(25):
            assert edge.get(f"/v2/schedule/demo{i}", headers=site).status_code == 200
        assert log.read_text().splitlines()[-1].endswith(label)
        site["X-Test-Time"] = str(now + 300000)
    assert edge.get("/v2/home/demo0", headers=site).status_code == 200
    assert log.read_text().splitlines()[-1].endswith("web-repeat")
    edge.cookies.clear()
    site["X-Test-Time"] = str(now)
    assert edge.get("/v2/meta", headers=site).status_code == 200
    site["X-Test-Time"] = str(now + 300000)
    assert edge.get("/v2/home/demo0", headers=site).status_code == 200
    assert log.read_text().splitlines()[-1].endswith("web-new")


@pytest.mark.parametrize("edge", ["limited"], indirect=True)
def test_bulk_quota_only_slows_new_reads_in_one_session(edge):
    now = int(time.time() * 1000)
    site = SITE | {"X-Test-Time": str(now)}
    assert edge.get("/v2/meta", headers=site).status_code == 200
    for window in (0, 1):
        site["X-Test-Time"] = str(now + window * 300000)
        for i in range(25):
            last = edge.get(f"/v2/schedule/demo{i}", headers=site)
            assert last.status_code == 200
    for i in range(25, 29):
        assert edge.get(f"/v2/home/demo{i}", headers=site).status_code == 200
    denied = edge.get("/v2/home/demo29", headers=site)
    assert denied.status_code == 429 and "no-store" in denied.headers["cache-control"]
    conditional = site | {"If-None-Match": last.headers["etag"]}
    assert edge.get("/v2/schedule/demo24", headers=conditional).status_code == 304
    for path in ("/v2/home/demo0", "/v2/app", "/v2/meta"):
        assert edge.get(path, headers=site).status_code == 200
    site["X-Test-Time"] = str(now + 600000)
    assert edge.get("/v2/home/demo29", headers=site).status_code == 200
    edge.cookies.clear()
    site["X-Test-Time"] = str(now)
    assert edge.get("/v2/meta", headers=site).status_code == 200
    site["X-Test-Time"] = str(now + 300000)
    assert edge.get("/v2/home/demo29", headers=site).status_code == 200


@pytest.mark.parametrize("edge", ["limited"], indirect=True)
def test_cookie_waves_do_not_block_shared_ip(edge, tmp_path):
    log = tmp_path / "whensclass.access.log"
    for window, label in [(1, "issued-peak"), (2, "issued-again"), (4, "issued-peak")]:
        for i in range(97):
            edge.cookies.clear()
            headers = SITE | {"X-Test-Time": str(window * 300000)}
            reply = edge.get(f"/v2/home/demo{i}", headers=headers)
            assert reply.status_code == 200 and "set-cookie" in reply.headers
        assert log.read_text().splitlines()[-1].split()[-2] == label
    assert edge.get("/v2/app", headers=API).status_code == 200


@pytest.mark.parametrize("edge", ["limited"], indirect=True)
@pytest.mark.parametrize("client", ["guest", "no-cookie", "rotating"])
def test_repeated_bulk_reads_stay_on_one_connection(edge, client):
    start = int(time.time() * 1000)
    for window in (0, 1):
        headers = (API if client == "guest" else SITE) | {"X-Test-Time": str(start + window * 300000)}
        for i in range(102):
            edge.cookies.clear()
            if client == "rotating":
                assert edge.get("/v2/meta", headers=headers).status_code == 200
                assert edge.cookies.get("__Host-wc-session")
            reply = edge.get(f"/v2/home/demo{i}", headers=headers)
            assert reply.status_code == (429 if window and i == 101 else 200)

    assert edge.get("/v2/schedule/demo0", headers=headers).status_code == 200
    assert edge.get("/v2/app", headers=headers).status_code == 200
    with httpx.Client(base_url=edge.base_url, verify=False, trust_env=False) as other:
        assert other.get("/v2/home/demo101", headers=headers).status_code == 200


@pytest.mark.parametrize("edge", ["limited"], indirect=True)
def test_expired_cookie_renewed_with_cached_schedule(edge):
    now = int(time.time()) * 1000
    first = edge.get("/v2/home/a", headers=SITE | {"X-Test-Time": str(now)})
    before = edge.cookies.get("__Host-wc-session")
    headers = SITE | {"If-None-Match": first.headers["etag"]}
    valid = edge.get("/v2/home/a", headers=headers | {"X-Test-Time": str(now + 1799000)})
    assert valid.status_code == 304 and "set-cookie" not in valid.headers
    expired = edge.get("/v2/home/a", headers=headers | {"X-Test-Time": str(now + 1800000)})
    assert expired.status_code == 304 and "set-cookie" in expired.headers
    assert before and before != edge.cookies.get("__Host-wc-session")


def test_push_key_is_native_but_writes_stay_with_owner(edge):
    key = edge.get("/v2/push/key", headers=SAME)
    assert key.status_code == 200 and key.json()["extraGone"] is True
    assert edge.get("/v1/push/key", headers=SAME | {"If-None-Match": key.headers["etag"]}).status_code == 304
    response = edge.post("/v2/push/remove", json={}, headers=SAME | {"Cookie": "test=1"})
    assert response.json() == ["python", None]


def test_day_image_uses_rust(edge, tmp_path):
    from whensclass.domain.models import GroupRef, Lesson, Snapshot
    from whensclass.storage.snapshot_store import SnapshotStore

    today = dt.datetime.now(ZoneInfo("Asia/Novosibirsk")).date()
    snapshot = Snapshot("Учебный лист", dates=[today], groups=[GroupRef("А", "a", 4)],
                        schedule={"a": {today: [Lesson(1, "Физика")]}})
    SnapshotStore(tmp_path).put(snapshot, dt.datetime.now(dt.UTC))
    first = edge.get(f"/v1/day-image/a/{today}.png", headers=SAME)
    assert first.status_code == 200 and first.headers["content-type"] == "image/png"
    assert edge.get(f"/v2/day-image/a/{today}.png", headers=SAME | {"If-None-Match": first.headers["etag"]}).status_code == 304


@pytest.mark.parametrize("edge", [True], indirect=True)
def test_v2_stays_online_when_v1_is_retired(edge):
    assert edge.get("/v1/meta").status_code == 410
    assert edge.get("/v1/schedule/a").status_code == 410
    assert edge.post("/v1/push/subscribe").status_code == 410
    assert edge.get("/v1/app").json()["versionCode"] == 12
    assert edge.get("/v2/meta").json()["groups"] == 1
    assert edge.get("/v2/schedule/a").json()["g"] == "a"
    assert edge.get("/v2/home/a").json()["schedule"]["g"] == "a"
    assert edge.post("/v2/push/subscribe", headers=CROSS).status_code == 403

def test_read_routes(edge):
    for version in ("v1", "v2"):
        for route in ("app", "groups", "teachers", "exams", "retakes", "meta", "rooms"):
            url = f"/{version}/{route}"
            assert edge.get(url, headers=CROSS).status_code == 403
            assert edge.post(url).status_code == 403
            reply = edge.get(url, headers=SAME)
            assert reply.status_code == 200 and isinstance(reply.json(), dict)
            assert edge.head(url).headers["etag"] == reply.headers["etag"]
            assert edge.get(url, headers={"If-None-Match": reply.headers["etag"]}).status_code == 304
        assert edge.get(f"/{version}/retakes").headers["content-encoding"] == "gzip"
        assert edge.get(f"/{version}/teacher/missing").json() == {"error": "преподаватель не найден"}
        assert edge.get(f"/{version}/app?channel=missing").status_code == 404


@pytest.mark.parametrize("edge", ["native"], indirect=True)
def test_native_owner_serves_push_health_and_read_failover(edge, native_server, tmp_path):
    assert edge.get("/healthz").json()["status"] == "stale"
    endpoint = "https://web.push.apple.com/test"
    key = edge.get("/v2/push/key").json()["key"]
    keys = {"auth": base64.urlsafe_b64encode(bytes(16)).decode(), "p256dh": key}
    body = {"endpoint": endpoint, "keys": keys, "kind": "group", "id": "a", "changes": True}
    assert edge.post("/v2/push/subscribe", json=body, headers=SAME).status_code == 204
    before = edge.get("/v2/home/a", headers=SAME)
    assert before.status_code == 200
    native_server.terminate()
    native_server.wait(timeout=5)
    assert edge.get("/v2/home/a", headers=SAME).json() == before.json()
    assert edge.get("/v1/schedule/a", headers=SAME).json()["g"] == "a"
    assert edge.post("/v1/push/remove", json={"endpoint": endpoint}, headers=SAME).status_code == 204
    assert json.loads((tmp_path / "push.json").read_text()) == {"subs": []}


def test_read_failover(edge, tmp_path, native_server):
    assert edge.get("/v2/meta", headers=SAME).json()["groups"] == 1
    # Нет сокета Rust — запрос с тем же каналом должен дойти до резерва без cookie.
    native_server.terminate()
    native_server.wait(timeout=5)
    for version in ("v1", "v2"):
        url = f"/{version}/app?channel=tested"
        assert edge.get(url, headers=CROSS).status_code == 403
        assert edge.get(url, headers=SAME).json() == [url, None]
        assert edge.get(f"/{version}/meta").json() == [f"/{version}/meta", None]

    (tmp_path / "rs.sock").unlink(missing_ok=True)
    with subprocess.Popen(native_server.args) as restarted:
        try:
            for _ in range(50):
                if isinstance(edge.get("/v2/meta").json(), dict):
                    break
                time.sleep(.1)
            else:
                pytest.fail("После возврата сокета запросы остались на резерве")
        finally:
            restarted.terminate()
