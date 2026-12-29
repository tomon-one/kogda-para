"""Запасной путь к Google через exit: когда идёт, что отдаёт наверх и что
уходит на exit."""

from __future__ import annotations

import gzip
import hashlib
import json
import sys
import threading
import time

import httpx
import pytest

from whensclass.config import settings
from whensclass.service import clock
from whensclass.sources import gsheets


@pytest.fixture
def exit_on(monkeypatch, tmp_path, google):
    """Подменяем только ssh в PATH дочернего процесса, включая чтение ключа с stdin."""
    monkeypatch.setattr(settings, "exit_ssh", "wc-fetch@exit.example:2222")
    monkeypatch.setenv("PATH", str(tmp_path))
    ssh = tmp_path / "ssh"
    ssh.write_text(f"#!{sys.executable}\n" + """
import json, sys, time
from pathlib import Path
path = Path(__file__).parent
with (path / "calls").open("a") as out:
    print(json.dumps([sys.argv, sys.stdin.read()]), file=out)
reply = json.loads((path / "reply").read_text())
time.sleep(reply["delay"])
sys.stdout.buffer.write(reply["stdout"].encode())
sys.stderr.write(reply["stderr"])
sys.exit(reply["code"])
""")
    ssh.chmod(0o700)

    class Exit:
        def reply(self, stdout="\ufeffДата,ИСП-924/1\n", code=0, stderr="", delay=0):
            response = {"stdout": stdout, "code": code, "stderr": stderr, "delay": delay}
            (tmp_path / "reply").write_text(json.dumps(response))

        @property
        def calls(self):
            calls = tmp_path / "calls"
            return [json.loads(line) for line in calls.read_text().splitlines()] if calls.exists() else []

    stub = Exit()
    stub.reply()
    return stub


def test_google_answers_directly_exit_is_not_used(google, exit_on):
    google.reply = httpx.Response(200, text="a,b\n", headers={"content-type": "text/csv"})
    assert gsheets.fetch_sheet_csv("123") == "a,b\n"
    assert google.requests[0][0].endswith("/export?format=csv&gid=123")
    assert exit_on.calls == []


def test_redirected_csv_keeps_line_breaks_and_decodes_gzip(google, exit_on):
    csv = "Дата,Группа\r\nПн,1\r\n"

    def redirect(request):
        if request.path != "/export":
            return httpx.Response(302, headers={"location": "/export"})
        data = gzip.compress(b"\xef\xbb\xbf" + csv.encode())
        request.send_response(200)
        request.send_header("Content-Encoding", "gzip")
        request.end_headers()
        request.wfile.write(data)

    google.reply = redirect
    assert gsheets.fetch_sheet_csv("123") == csv
    assert len(google.requests) == 2 and not exit_on.calls


def test_unchanged_csv_is_compared_after_decoding_and_bom(google, exit_on):
    csv = "Дата,Группа\r\nПн,1\r\n"
    digest = hashlib.sha256(csv.encode()).hexdigest()
    google.reply = httpx.Response(200, content=b"\xef\xbb\xbf" + csv.encode())
    assert gsheets.fetch_sheet_csv("123", if_digest=digest) is None
    google.reply = httpx.Response(200, content=(csv + "\n").encode())
    assert gsheets.fetch_sheet_csv("123", if_digest=digest) == csv + "\n"
    google.reply = httpx.Response(200, content=b"")
    assert gsheets.fetch_sheet_csv("123", if_digest=digest) == ""
    assert not exit_on.calls


def test_sheet_index_keeps_hidden_and_zero_gid(google):
    google.reply = httpx.Response(200, json={"sheets": [
        {"properties": {"title": "Скрытый", "sheetId": 0, "hidden": True}},
        {"properties": {"title": "Лист", "sheetId": 42}},
    ]})
    assert gsheets.list_sheets_via_api("test-only") == [
        gsheets.SheetInfo("Скрытый", "0", True), gsheets.SheetInfo("Лист", "42"),
    ]
    path, headers = google.requests[0]
    assert "test-only" not in path and headers["X-Goog-Api-Key"] == "test-only"


def test_sheet_index_does_not_forward_key_to_redirect(google, exit_on):
    google.reply = httpx.Response(302, headers={"location": "/unexpected"})
    with pytest.raises(httpx.HTTPStatusError) as caught:
        gsheets.list_sheets_via_api("test-only")
    assert caught.value.response.status_code == 302
    assert len(google.requests) == 1 and not exit_on.calls


def test_partial_download_is_replaced_by_complete_exit_reply(google, exit_on):
    google.reply = httpx.Response(200, content=b"partial", headers={"Content-Length": "500"})
    assert gsheets.fetch_sheet_csv("123") == "Дата,ИСП-924/1\n"
    assert len(exit_on.calls) == 1


def test_exit_does_not_wait_for_oversized_sheet(monkeypatch, exit_on):
    monkeypatch.setattr(gsheets, "MAX_SHEET_CHARS", 64)
    exit_on.reply("x" * 512_000)
    with pytest.raises(gsheets.SheetTooLarge) as caught:
        gsheets.fetch_sheet_csv("1", title="Лист")
    assert caught.value.title == "Лист"


def test_google_unreachable_sheet_comes_through_exit(exit_on):
    assert gsheets.fetch_sheet_csv("656498718") == "Дата,ИСП-924/1\n"
    command, stdin = exit_on.calls[0]
    assert command[-3:] == ["wc-fetch@exit.example", "csv", "656498718"]
    assert ["-p", "2222"] == command[command.index("-p"):command.index("-p") + 2]
    for option in ("BatchMode=yes", "StrictHostKeyChecking=yes", "IdentitiesOnly=yes"):
        assert option in command
    assert stdin == ""


def test_late_download_stops_before_next_chunk_or_exit(monkeypatch, google, exit_on):
    closed = threading.Event()

    def chunks(request):
        request.send_response(200)
        request.send_header("Content-Length", "100")
        request.end_headers()
        request.wfile.write(b"first")
        request.connection.settimeout(3)
        if request.connection.recv(1) == b"":
            closed.set()

    google.reply = chunks
    monkeypatch.setattr(clock, "REFRESH_SECONDS", 0.5)
    with clock.refresh_budget(), pytest.raises(clock.RefreshTimeout):
        gsheets.fetch_sheet_csv("1")
    assert closed.wait(1)
    assert not exit_on.calls


def test_redirect_and_ssh_share_download_time(monkeypatch, google, exit_on):
    def redirect(request):
        if request.path != "/export":
            time.sleep(0.35)
            return httpx.Response(302, headers={"location": "/export"})

    google.reply = redirect
    monkeypatch.setattr(clock, "REFRESH_SECONDS", 1)
    exit_on.reply(delay=0.85)
    with clock.refresh_budget(), pytest.raises(clock.RefreshTimeout):
        gsheets.fetch_sheet_csv("1")
    assert len(google.requests) == 2 and len(exit_on.calls) == 1


def test_redirect_then_exit_with_time_remaining(google, exit_on):
    def redirect(request):
        if request.path != "/export":
            return httpx.Response(302, headers={"location": "/export"})

    google.reply = redirect
    with clock.refresh_budget():
        assert gsheets.fetch_sheet_csv("1") == "Дата,ИСП-924/1\n"
    assert len(google.requests) == 2 and len(exit_on.calls) == 1


def test_without_exit_the_network_error_goes_up(monkeypatch, google):
    monkeypatch.setattr(settings, "exit_ssh", None)
    with pytest.raises(httpx.ConnectError):
        gsheets.fetch_sheet_csv("1")


def test_google_error_code_is_not_a_reason_to_go_around(google, exit_on):
    # Закрытую таблицу или мёртвый ключ exit не починит.
    google.reply = httpx.Response(403, text="нет")
    with pytest.raises(httpx.HTTPStatusError):
        gsheets.fetch_sheet_csv("1")
    assert exit_on.calls == []


def test_exit_failed_too_the_original_error_goes_up(exit_on):
    exit_on.reply(code=255, stderr="Connection refused")
    with pytest.raises(httpx.ConnectError):
        gsheets.fetch_sheet_csv("1")


def test_page_instead_of_csv_through_exit_is_a_closed_sheet(exit_on):
    exit_on.reply("<!DOCTYPE html><html>sign in</html>")
    with pytest.raises(gsheets.SheetClosed):
        gsheets.fetch_sheet_csv("1")


def test_api_key_goes_to_exit_on_stdin_not_in_arguments(exit_on):
    exit_on.reply('{"sheets":[{"properties":{"sheetId":656498718,"title":"groups 22.09","hidden":false}}]}')
    sheets = gsheets.list_sheets_via_api("секретный-ключ")
    assert sheets == [gsheets.SheetInfo(title="groups 22.09", gid="656498718", hidden=False)]
    command, stdin = exit_on.calls[0]
    assert command[-1] == "sheets"
    assert not any("секретный-ключ" in part for part in command)
    assert stdin == "секретный-ключ\n"


def test_google_error_through_exit_keeps_its_code(exit_on):
    """curl -f на exit: Google ответил 400 — это мёртвый gid, а не сеть."""
    exit_on.reply(code=22, stderr="curl: (22) The requested URL returned error: 400")
    with pytest.raises(httpx.HTTPStatusError) as caught:
        gsheets.fetch_sheet_csv("1")
    assert caught.value.response.status_code == 400


def test_gid_that_is_not_a_number_is_dropped(exit_on):
    exit_on.reply('{"sheets":[{"properties":{"sheetId":"../../x","title":"groups"}}]}')
    assert gsheets.list_sheets_via_api("ключ") == [gsheets.SheetInfo(title="groups", gid=None)]


def test_exit_setting_without_port_does_not_call_ssh(monkeypatch, exit_on):
    monkeypatch.setattr(settings, "exit_ssh", "wc-fetch@exit.example")
    with pytest.raises(httpx.ConnectError):
        gsheets.fetch_sheet_csv("1")
    assert exit_on.calls == []


def test_429_goes_up_and_is_remembered(google, exit_on, tmp_path, monkeypatch):
    start = time.time_ns() // 1_000_000
    google.reply = httpx.Response(429, text="slow down")
    with pytest.raises(httpx.HTTPStatusError) as caught:
        gsheets.fetch_sheet_csv("1")
    assert caught.value.response.status_code == 429
    assert gsheets.throttled()
    assert exit_on.calls == []
    path = tmp_path / "sheets-pause.json"
    deadline = int(path.read_text())
    assert start + 1_800_000 <= deadline <= time.time_ns() // 1_000_000 + 1_800_000
    monkeypatch.setattr(gsheets, "_pause_until", 0.0)
    assert gsheets.throttled()
    with pytest.raises(httpx.TransportError):
        gsheets.list_sheets_via_api("ключ")
    # Между проверкой в службе и запуском загрузчика пауза могла появиться на диске.
    monkeypatch.setattr(gsheets, "throttled", lambda: False)
    with pytest.raises(httpx.TransportError):
        gsheets.fetch_sheet_csv("2")
    assert len(google.requests) == 1 and not exit_on.calls
    assert int(path.read_text()) == deadline


def test_unwritable_pause_still_blocks_in_memory(google, monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "state_dir", str(tmp_path / "missing"))
    google.reply = httpx.Response(429)
    with pytest.raises(httpx.HTTPStatusError):
        gsheets.fetch_sheet_csv("1")
    assert gsheets.throttled()


@pytest.mark.parametrize("data", ["?", "-1", "999999999999999999999"])
def test_broken_pause_does_not_stop_downloads(google, tmp_path, data):
    (tmp_path / "sheets-pause.json").write_text(data)
    google.reply = httpx.Response(200, text="a,b")
    assert gsheets.fetch_sheet_csv("1") == "a,b"


def test_google_busy_through_exit_quiets_the_optional_requests(monkeypatch, exit_on):
    """429 от Google через exit — так же «полчаса тишины» для пересдач и сверки."""
    exit_on.reply(code=22, stderr="curl: (22) The requested URL returned error: 429")
    with pytest.raises(httpx.HTTPStatusError):
        gsheets.fetch_sheet_csv(gid="1")
    assert gsheets.throttled()
    monkeypatch.setattr(gsheets, "_pause_until", 0.0)
    assert gsheets.throttled()
