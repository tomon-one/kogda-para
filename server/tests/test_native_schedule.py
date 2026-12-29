import datetime as dt
import gzip
import json
import random
import subprocess

import pytest
from fastapi import FastAPI
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.testclient import TestClient
from test_api import FakeRefresher

from whensclass.api import home, routes
from whensclass.api.native_schedule import NativeSchedule
from whensclass.parser.csv_schedule import FIXTURE
from whensclass.parser.export import parse_export
from whensclass.service import clock
from whensclass.storage.snapshot_store import SnapshotStore


@pytest.fixture
def native(tmp_path, rust_binary):
    backend = NativeSchedule(tmp_path, rust_binary)
    yield backend
    backend.close()


@pytest.mark.parametrize("endpoint", ["v1/schedule", "v2/home", "v1/groups"])
def test_native_http_cache_gzip_and_snapshot(endpoint, fixture_csv, tmp_path, monkeypatch, native):
    today = dt.date(2026, 9, 7)
    monkeypatch.setattr(routes, "_today", lambda: today)
    gen = dt.datetime(2026, 9, 7, tzinfo=dt.UTC)
    snapshot = parse_export(fixture_csv, "расписание", "42", FIXTURE, today)
    store = SnapshotStore(tmp_path)
    store.put(snapshot, gen)
    app = FastAPI()
    app.include_router(routes.router)
    app.add_middleware(GZipMiddleware, minimum_size=500)
    app.state.store = store
    app.state.refresher = FakeRefresher()
    path = f"/{endpoint}/isp-924-2?from=2026-09-07&days=14&marks=1"
    if endpoint == "v1/groups":
        path = "/v1/groups"
    headers = {"Accept-Encoding": "gzip"}
    try:
        with TestClient(app) as client:
            baseline = client.get(path, headers=headers)
            assert baseline.status_code == 200
            tag = baseline.headers["etag"]
            app.state.native_schedule = native
            assert client.get(path, headers=headers).headers["etag"] == tag
            native._loading.result(timeout=5)
            with monkeypatch.context() as patch:
                if endpoint == "v2/home":
                    def unexpected_fallback(*args, **kwargs):
                        pytest.fail("прогретый запрос v2 должен собрать Rust")

                    patch.setattr(home, "home_response", unexpected_fallback)
                if endpoint == "v1/groups":
                    patch.setattr(routes, "groups_payload", lambda *_: pytest.fail("список должен собрать Rust"))
                with client.stream("GET", path, headers=headers) as reply:
                    assert reply.status_code == 200
                    assert reply.headers.get("content-encoding") == baseline.headers.get("content-encoding")
                    assert reply.headers["etag"] == tag
                    wire = b"".join(reply.iter_raw())
                    assert (gzip.decompress(wire) if reply.headers.get("content-encoding") == "gzip" else wire) == baseline.content
            assert native._process.poll() is None
            cached = client.get(path, headers=headers | {"If-None-Match": tag})
            assert cached.status_code == 304 and not cached.content
            new = parse_export(fixture_csv, "новое расписание", "42", FIXTURE, today)
            store.put(new, gen + dt.timedelta(seconds=1))
            replaced = client.get(path, headers=headers | {"If-None-Match": tag})
            assert replaced.status_code == 200 and replaced.headers["etag"] != tag
            native._loading.result(timeout=5)
            assert native._snapshot is new and native._process.poll() is None
            if endpoint != "v1/groups":
                assert "новое расписание" in replaced.text
            assert client.get(path, headers=headers).content == replaced.content
            if endpoint != "v1/groups":
                assert client.get(path.replace("isp-924-2", "no-group")).status_code == 404
    finally:
        native.close()


def test_native_home_paginates_teacher_and_enforces_wire_limit(fixture_csv, tmp_path, monkeypatch, native):
    today = dt.date(2026, 9, 7)
    monkeypatch.setattr(routes, "_today", lambda: today)
    rng = random.Random(42)
    subjects = [rng.randbytes(9300).hex() for _ in range(3)]
    data = {
        "kind": "teacher", "g": "teacher", "gn": "Иванов И. И.",
        "days": [
            {"d": (today + dt.timedelta(days=i)).isoformat(), "l": [{"n": 1, "s": subject}]}
            for i, subject in enumerate(subjects)
        ],
    }

    def teacher_answer(_snapshot, _teachers, _known, _id, start, days, *_args, **_kwargs):
        end = start + dt.timedelta(days=days)
        return data | {
            "days": [day for day in data["days"] if start.isoformat() <= day["d"] < end.isoformat()],
        }

    monkeypatch.setattr(home, "teacher_answer", teacher_answer)
    store = SnapshotStore(tmp_path)
    store.put(parse_export(fixture_csv, "расписание", "42", FIXTURE, today),
              dt.datetime(2026, 9, 7, tzinfo=dt.UTC))
    app = FastAPI()
    app.include_router(routes.router)
    app.state.store = store
    app.state.refresher = FakeRefresher()
    path = "/v2/home/teacher?kind=teacher&days=3"
    headers = {"Accept-Encoding": "gzip"}
    with TestClient(app) as client:
        expected = client.get(path, headers=headers)
        app.state.native_schedule = native
        client.get(path, headers=headers)
        native._loading.result(timeout=5)

        def unexpected_fallback(*args, **kwargs):
            pytest.fail("прогретые страницы v2 должен собрать Rust")

        monkeypatch.setattr(home, "home_response", unexpected_fallback)
        with client.stream("GET", path, headers=headers) as reply:
            assert reply.status_code == 200
            assert reply.headers["etag"] == expected.headers["etag"]
            wire = b"".join(reply.iter_raw())
            assert len(wire) <= 14_000
            assert gzip.decompress(wire) == expected.content
        body = json.loads(expected.content)
        assert len(body["schedule"]["days"]) == 1
        following = body["next"]
        response = client.get("/v2/home/teacher", params={"kind": "teacher", **following}, headers=headers)
        assert response.json()["schedule"]["days"][0]["d"] == following["from"]
        assert client.get(path, headers={"Accept-Encoding": "identity"}).status_code == 413
        assert client.get(path, headers={"Accept-Encoding": "*;q=0"}).status_code == 406
        cached = client.get(path, headers=headers | {"If-None-Match": '"old", ' + expected.headers["etag"]})
        assert cached.status_code == 304 and not cached.content


def test_teacher_sheet_reports_an_unavailable_rust_binary(tmp_path, monkeypatch):
    from test_crosscheck import SHEET

    from whensclass.parser import native as parser

    monkeypatch.setattr(parser, "BINARY", tmp_path / "missing-parser")
    with pytest.raises(parser.ParserUnavailable):
        parser.parse_teacher_sheet(SHEET)


def test_teacher_lookup_uses_only_remaining_time(monkeypatch):
    from whensclass.parser import native as parser

    elapsed = 0
    monkeypatch.setattr(clock, "monotonic", lambda: elapsed)
    timeouts = []

    def timeout(*args, **kwargs):
        timeouts.append(kwargs["timeout"])
        raise subprocess.TimeoutExpired("parser", kwargs["timeout"])

    monkeypatch.setattr(parser.subprocess, "run", timeout)
    with clock.refresh_budget():
        elapsed = 117
        with pytest.raises(clock.RefreshTimeout):
            parser.parse_teacher_sheet("лист")
    with pytest.raises(parser.ParserUnavailable):
        parser.parse_teacher_sheet("лист")
    assert timeouts == [3, 30]
