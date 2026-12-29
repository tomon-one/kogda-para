"""Обычные и массовые чтения расписания с одного адреса."""
import datetime as dt
import time
from zoneinfo import ZoneInfo

import httpx
import pytest
import test_nginx_api as nginx

edge = nginx.edge
native_server = nginx.native_server
pytestmark = pytest.mark.parametrize("edge", ["limited"], indirect=True)


@pytest.mark.parametrize("browser", [False, True])
def test_repeated_sequence_of_new_clients(edge, browser, tmp_path):
    start = int(time.time() * 1000)
    for window in range(3):
        headers = (nginx.SITE if browser else nginx.API) | {"X-Test-Time": str(start + window * 300000)}
        for i in range(110):
            edge.cookies.clear()
            if browser:
                assert edge.get("/v2/meta", headers=headers).status_code == 200
                assert edge.cookies.get("__Host-wc-session")
            reply = edge.get(f"/v2/home/demo{i}", headers=headers | {"Connection": "close"})
            assert reply.status_code == 200

        assert edge.get("/v2/app", headers=headers).status_code == 200
        assert edge.get("/v2/schedule/demo0", headers=headers | {"Connection": "close"}).status_code == 200
    log = (tmp_path / "whensclass.access.log").read_text()
    assert log.count("first-bulk") == 2 * (110 - 96)
    assert "demo" not in log and "unavailable" not in log


def test_shared_network_same_groups_in_other_order(edge, tmp_path):
    for window, groups in enumerate((range(120), reversed(range(120)))):
        headers = nginx.API | {"Connection": "close", "X-Test-Time": str(window * 300000)}
        for i in groups:
            assert edge.get(f"/v2/home/demo{i}", headers=headers).status_code == 200
    assert "first-bulk" not in (tmp_path / "whensclass.access.log").read_text()


def test_new_and_returning_visitors_can_open_the_next_group(edge, tmp_path):
    start = int(time.time() * 1000)
    headers = nginx.SITE | {"Connection": "close", "X-Test-Time": str(start)}
    assert edge.get("/v2/meta", headers=headers).status_code == 200
    assert edge.get("/v2/home/a", headers=headers).status_code == 200
    cookie = "__Host-wc-session=" + edge.cookies["__Host-wc-session"]
    edge.cookies.clear()
    log = tmp_path / "whensclass.access.log"
    for window in (0, 1):
        guest = nginx.API | {"Connection": "close", "X-Test-Time": str(start + window * 300000)}
        for i in range(103):
            if window and i == 101:
                assert edge.get("/v2/home/demo101", headers=guest | {"Cookie": cookie}).status_code == 200
                assert "first-bulk" not in log.read_text().splitlines()[-1]
                site = guest | nginx.SITE
                assert edge.get("/v2/meta", headers=site).status_code == 200
                assert edge.get("/v2/schedule/demo101", headers=site).status_code == 200
                assert "first-bulk" in log.read_text().splitlines()[-1]
                edge.cookies.clear()
            reply = edge.get(f"/v2/home/demo{i}", headers=guest)
            assert reply.status_code == 200
    assert edge.get("/v2/home/a", headers=guest).status_code == 200


def test_wide_read_limit_survives_the_window_boundary(edge):
    headers = nginx.API | {"X-Test-Time": "299000"}
    for i in range(124):
        response = edge.get(f"/v2/home/demo{i}", headers=headers)
        assert response.status_code == 200
    path = "/v2/home/demo124"
    denied = edge.get(path, headers=headers)
    assert denied.status_code == 429 and "no-store" in denied.headers["cache-control"]
    assert edge.get("/v2/schedule/demo0", headers=headers).status_code == 200
    conditional = headers | {"If-None-Match": response.headers["etag"]}
    assert edge.get("/v2/home/demo123", headers=conditional).status_code == 304

    headers["X-Test-Time"] = "300000"
    assert edge.get(path, headers=headers).status_code == 429
    for allowed in ("/v2/app", "/v2/meta"):
        assert edge.get(allowed, headers=headers).status_code == 200
    with httpx.Client(base_url=edge.base_url, verify=False, trust_env=False) as neighbor:
        assert neighbor.get(path, headers=headers).status_code == 200
    headers["X-Test-Time"] = "599000"
    assert edge.get(path, headers=headers).status_code == 200


def test_wide_read_requires_mostly_distinct_schedules(edge):
    headers = nginx.API | {"X-Test-Time": "1000"}
    for i in [0] * 40 + list(range(130)):
        assert edge.get(f"/v2/home/demo{i}", headers=headers).status_code == 200


def test_wide_image_reads_follow_the_browser_session(edge, tmp_path):
    from whensclass.domain.models import GroupRef, Lesson, Snapshot
    from whensclass.storage.snapshot_store import SnapshotStore

    today = dt.datetime.now(ZoneInfo("Asia/Novosibirsk")).date()
    groups = [GroupRef(f"Б-{i}", f"demo{i}", 4 + 3*i) for i in range(30)]
    snapshot = Snapshot("Учебный лист", dates=[today], groups=groups,
                        schedule={g.id: {today: [Lesson(1, "Физика")]} for g in groups})
    SnapshotStore(tmp_path).put(snapshot, dt.datetime.now(dt.UTC))
    headers = nginx.SITE | {"X-Test-Time": str(int(time.time() * 1000))}
    assert edge.get("/v2/meta", headers=headers).status_code == 200
    for i in range(30):
        assert edge.get(f"/v2/day-image/demo{i}/{today}.png", headers=headers).status_code == 200
    with httpx.Client(base_url=edge.base_url, verify=False, trust_env=False) as other:
        shared = headers | {"Cookie": "__Host-wc-session=" + edge.cookies["__Host-wc-session"]}
        for i in range(4):
            assert other.get(f"/v2/home/demo{i}", headers=shared).status_code == 200
        assert other.get("/v2/home/demo4", headers=shared).status_code == 429
        assert other.get("/v2/home/demo4", headers=headers).status_code == 200
