import csv
import gzip
import io
import os
import pathlib
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from whensclass.config import settings
from whensclass.parser.csv_schedule import FIXTURE, FULL_SHEET, Limits
from whensclass.parser.native import BINARY, parse_group_sheet
from whensclass.service import alerts
from whensclass.service import refresher as refresher_mod
from whensclass.sources import gsheets, sheet_index

FIXTURES = pathlib.Path(__file__).parent / "fixtures"
GOLDEN = pathlib.Path(__file__).parent / "golden"


@pytest.fixture
def google(monkeypatch):
    """Локальный источник для настоящего загрузчика. По умолчанию обрывает соединение."""
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            self.server.requests.append((self.path, self.headers))
            response = self.server.reply
            if callable(response):
                response = response(self)
            if response is not None:
                self.send_response(response.status_code)
                for key, value in response.headers.items():
                    self.send_header(key, value)
                self.end_headers()
                self.wfile.write(response.content)

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        server.requests = []
        server.reply = None
        url = f"http://127.0.0.1:{server.server_port}"
        monkeypatch.setattr(gsheets, "_EXPORT", url)
        monkeypatch.setattr(gsheets, "_API", url)
        monkeypatch.setattr(settings, "exit_ssh", None)
        monkeypatch.setenv("NO_PROXY", "127.0.0.1")
        worker = threading.Thread(target=server.serve_forever, args=(0.01,), daemon=True)
        worker.start()
        try:
            yield server
        finally:
            server.shutdown()
            worker.join()


@pytest.fixture(scope="session")
def rust_binary():
    binary = pathlib.Path(os.environ.get("WHENSCLASS_TEST_SCHEDULE_BIN", BINARY)).resolve()
    if not binary.is_file():
        pytest.skip("нужна release-сборка Rust")
    return binary


def parse_sheet(rows, title, limits=FULL_SHEET, around=None, previous=None, teacher_pairs=None):
    """Отредактированные строки фикстуры отправляем в тот же разбор, что и сырой CSV."""
    buffer = io.StringIO()
    csv.writer(buffer).writerows(rows)
    return parse_group_sheet(buffer.getvalue(), title, None, limits, around, previous, teacher_pairs)


def cell_lessons(number, subject, room, teacher):
    """Минимальный лист, чтобы проверять ячейки тем же путём, что и при обновлении."""
    rows = [["", "", "Дисциплина Преподаватель А-1", "", "", "Ауд."]]
    for n in range(1, number):
        rows += [["", str(n)], ["", ""]]
    rows += [["", str(number), subject, "", "", room], ["", "", teacher]]
    rows[1][0] = "08.09.2026"
    snapshot = parse_sheet(rows, "лист", Limits(min_groups=1, min_dates=1, min_lessons=0))
    return snapshot.schedule["a-1"].get(snapshot.dates[0], [])


def parse_lesson(number, subject_raw, room_raw, teacher_raw):
    lessons = cell_lessons(number, subject_raw, room_raw, teacher_raw)
    if not lessons:
        return None
    (lesson,) = lessons
    return lesson


def split_teachers(text):
    return parse_lesson(1, "Информатика", "", text).teachers


@pytest.fixture(scope="session")
def fixture_csv() -> str:
    """Урезанный до нескольких групп лист от 02.09.2026 (см. tools/make_fixture.py)."""
    return gzip.decompress((FIXTURES / "2026-09-02.csv.gz").read_bytes()).decode("utf-8")


@pytest.fixture(autouse=True)
def _fresh_header_warnings():
    """Неувязки листа пишутся в журнал раз на процесс."""
    from whensclass.parser import groups

    groups._warned.clear()


@pytest.fixture(autouse=True)
def _google_not_throttled(monkeypatch, tmp_path):
    """Пауза на диске и в памяти не должна переходить из теста в тест."""
    from whensclass.sources import gsheets

    monkeypatch.setattr(settings, "state_dir", str(tmp_path))
    monkeypatch.setattr(gsheets, "_pause_until", 0.0)


@pytest.fixture
def sent(monkeypatch):
    box = []

    class Client:
        def __init__(self, *args, **kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def post(self, url, json=None):
            box.append(json)

            class R:
                status_code = 200

                def raise_for_status(self):
                    return None
            return R()

    monkeypatch.setattr(alerts.httpx, "Client", Client)
    monkeypatch.setattr(settings, "ntfy_topic", "тема")
    alerts._last_sent.clear()
    alerts._pending.clear()
    return box


@pytest.fixture
def sheet(monkeypatch, fixture_csv):
    """Лист, который служба «скачивает»: текст можно подменить в тесте."""
    box = {"text": fixture_csv}
    monkeypatch.setattr(sheet_index, "resolve_window", lambda *a, **k: [("лист", "656498718")])
    monkeypatch.setattr(gsheets, "fetch_sheet_csv", lambda gid=None, title=None, if_digest=None: box["text"])
    monkeypatch.setattr(refresher_mod, "_limits", lambda: FIXTURE)
    return box
