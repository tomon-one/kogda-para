"""Интеграция профиля nginx с njs и Rust. Пути бинарников задаёт локальный стенд."""
import contextlib
import datetime as dt
import json
import os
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


@pytest.fixture
def edge(tmp_path):
    nginx, njs = (os.getenv(k) for k in ("WHENSCLASS_TEST_NGINX", "WHENSCLASS_TEST_NJS"))
    if not nginx or not njs:
        pytest.skip("нужны nginx и ngx_http_js_module")
    binary = ROOT / "server/rust-parser/target/release/whensclass-parser"
    (tmp_path / "snapshot.json").write_text(json.dumps({
        "generated": "2026-12-13T00:00:00Z", "snapshot": {
            "dates": [dt.datetime.now(ZoneInfo("Asia/Novosibirsk")).date().isoformat()], "groups": [{"id": "a", "name": "А", "column": 4}],
            "schedule": {"a": {}},
        },
    }))
    app = FastAPI()
    app.include_router(attestation.router)

    @app.get("/v1/meta")
    async def meta(request: Request):
        path = request.url.path
        if request.url.query:
            path += "?" + request.url.query
        return [path, request.headers.get("cookie")]

    with socket.socket() as reserve:
        reserve.bind(("127.0.0.1", 0))
        port = reserve.getsockname()[1]
    with contextlib.ExitStack() as stack:
        upstream = uvicorn.Server(uvicorn.Config(app, uds=str(tmp_path / "py.sock"), access_log=False))
        thread = threading.Thread(target=upstream.run, daemon=True)
        thread.start()
        stack.callback(thread.join, 5)
        stack.callback(setattr, upstream, "should_exit", True)
        rust = subprocess.Popen([binary, "--http", tmp_path / "rs.sock", tmp_path])
        stack.callback(rust.wait)
        stack.callback(rust.terminate)
        subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "1",
                        "-subj", "/CN=localhost", "-keyout", tmp_path / "privkey.pem",
                        "-out", tmp_path / "fullchain.pem"], check=True, stderr=subprocess.DEVNULL)
        site = (ROOT / "server/deploy/whensclass.conf").read_text()
        # Внешние адреса, файлы и сокеты подменяются локальными. Правила запросов остаются штатными.
        first, servers = site.split("server {", 1)
        _, https = servers.split("server {", 1)
        site = first + "server {" + https
        for before, after in [
            ("77.91.112.39:443", f"127.0.0.1:{port}"),
            ("/opt/whensclass/server/deploy", str(ROOT / "server/deploy")),
            ("/opt/whensclass/site/main", str(ROOT / "web")),
            ("/etc/letsencrypt/live/kogda-para-nsk.ru", str(tmp_path)),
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
                if proc.poll() is not None or rust.poll() is not None:
                    pytest.fail("Локальная служба завершилась при старте")
                try:
                    if upstream.started and (tmp_path / "rs.sock").exists() and api.get("/").status_code == 200:
                        break
                except httpx.ConnectError:
                    pass
                time.sleep(.02)
            else:
                pytest.fail("Стенд не запустился")
            yield api


def test_browser_session_and_native_client(edge):
    assert edge.get("/", headers=CROSS).status_code == 200
    for path in ("/v1/meta", "/v1/schedule/a", "/v2/home/a", "/v1/push/key"):
        assert edge.get(path, headers=CROSS).status_code == 403
    assert edge.post("/v1/push/subscribe", headers=CROSS).status_code == 403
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
    response = edge.get("/v1/meta?check=1", headers=SAME)
    assert response.json() == ["/v1/meta?check=1", None] and "set-cookie" not in response.headers
    assert edge.get("/v1/schedule/a", headers=SAME).json()["g"] == "a"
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


def test_attestation_challenge_is_single_use(edge, monkeypatch, tmp_path):
    verifier = tmp_path / "verifier"
    verifier.write_text("#!/bin/sh\ncat >/dev/null\nexit 0\n")
    verifier.chmod(0o700)
    assert edge.post("/v2/attestation/challenge").status_code == 404
    monkeypatch.setenv("WHENSCLASS_ATTESTATION_VERIFIER", str(verifier))
    monkeypatch.setenv("WHENSCLASS_ATTESTATION_SIGNER_SHA256", "a" * 64)
    assert edge.post("/v2/attestation/challenge", headers=CROSS).status_code == 403
    assert edge.get("/v2/attestation/challenge").status_code == 405
    issued = edge.post("/v2/attestation/challenge").json()
    payload = {"package": "ru.whensclass.tested", "challenge": issued["challenge"],
               "signature": "AA==", "chain": ["AA==", "AA=="]}
    monkeypatch.delenv("WHENSCLASS_ATTESTATION_MAIN", raising=False)
    assert edge.post("/v2/attestation/complete", json=payload | {"package": "ru.whensclass"}).status_code == 403
    result = edge.post("/v2/attestation/complete", json=payload)
    assert result.status_code == 204 and result.headers["cache-control"] == "no-store"
    assert "X-WhensClass-Verified" not in result.headers
    ticket = result.headers["X-WhensClass-Quota"]
    assert edge.post("/v2/attestation/complete", json=payload).status_code == 403
    headers = {"X-WhensClass-Quota": ticket}
    statuses = [edge.get("/v2/home/a", headers=headers).status_code for _ in range(70)]
    assert 429 in statuses and 200 in statuses
    assert edge.get("/v2/home/a").status_code == 200
