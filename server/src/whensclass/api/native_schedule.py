"""Выдача расписания групп из снимка в отдельном процессе Rust."""

import json
import logging
import socket
import subprocess
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from ..domain.subjects import short_name
from ..service.bells import WINTER_BREAK_END, WINTER_SESSION_END, snapshot_bells
from ..storage.snapshot_store import _to_dict
from .payloads import _iso, schedule_payload, sheet_url

log = logging.getLogger(__name__)
BINARY = Path(__file__).resolve().parents[4] / "bin" / "whensclass-schedule"
UNAVAILABLE = object()


class NativeSchedule:
    def __init__(self, directory: Path, binary: Path = BINARY):
        self.directory = directory
        self.binary = binary
        self._lock = threading.Lock()
        self._process = None
        self._socket = None
        self._reader = None
        self._snapshot = None
        self._generated = None
        self._retry_after = 0.0
        self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="rust-schedule")
        self._loading = None

    def _open(self, snapshot, generated):
        self._close()
        subjects = {l.subject for days in snapshot.schedule.values() for ls in days.values() for l in ls}
        context = {
            "snapshot": _to_dict(snapshot),
            "generated": _iso(generated),
            "source_url": sheet_url(),
            "bells": snapshot_bells(snapshot),
            "short_names": {s: name for s in subjects if (name := short_name(s))},
            "calendar_window": [WINTER_SESSION_END.isoformat(), WINTER_BREAK_END.isoformat()],
            "unread_since": _iso(snapshot.unread_since) if snapshot.unread_since else None,
            "place_order": [day.isoformat() for day in snapshot.places],
        }
        with tempfile.TemporaryFile(mode="w+", encoding="utf-8", dir=self.directory) as source:
            json.dump(context, source, ensure_ascii=False, separators=(",", ":"))
            source.seek(0)
            parent, child = socket.socketpair()
            try:
                with child:
                    self._process = subprocess.Popen(
                        [self.binary, "--schedule-api", f"/proc/self/fd/{source.fileno()}"],
                        stdin=child, stdout=child, pass_fds=(source.fileno(),),
                    )
            except BaseException:
                parent.close()
                raise
        parent.settimeout(2.0)
        self._socket = parent
        self._reader = parent.makefile("rb")
        if self._reader.readline() != b"ready\n":
            raise ValueError("Rust не загрузил снимок")
        self._snapshot = snapshot
        self._generated = generated
        log.info("снимок расписания передан Rust, pid %d", self._process.pid)

    def _close(self):
        if self._reader is not None:
            self._reader.close()
        if self._socket is not None:
            self._socket.close()
        if self._process is not None:
            if self._process.poll() is None:
                self._process.kill()
            self._process.wait()
        self._process = self._socket = self._reader = None
        self._snapshot = self._generated = None

    def close(self):
        self._executor.shutdown(wait=True, cancel_futures=True)
        with self._lock:
            self._close()

    def _failed(self, exc):
        log.warning("Rust не собрал расписание, использую Python (%s)", type(exc).__name__)
        self._close()
        self._retry_after = time.monotonic() + 15

    def _prime(self, snapshot, generated):
        with self._lock:
            try:
                self._open(snapshot, generated)
            except (OSError, ValueError) as exc:
                self._failed(exc)

    def _try(self, snapshot, generated, operation):
        # Пока Rust занят, запрос может обслужить Python по тому же снимку.
        if self._lock.acquire(blocking=False):
            try:
                if time.monotonic() >= self._retry_after and (
                    self._generated is None or generated >= self._generated
                ):
                    if self._snapshot is not snapshot or self._generated != generated:
                        if self._loading is None or self._loading.done():
                            self._loading = self._executor.submit(self._prime, snapshot, generated)
                    else:
                        return operation()
            except (OSError, ValueError, AttributeError, KeyError) as exc:
                self._failed(exc)
            finally:
                self._lock.release()
        return UNAVAILABLE

    def groups(self, snapshot, generated):
        def read_groups():
            self._socket.sendall(b"groups\n")
            line = self._reader.readline()
            if not line.startswith(b'{"v":1,"gen":') or not line.endswith(b"}\n"):
                raise ValueError("неверный список групп Rust")
            return line[:-1]

        response = self._try(snapshot, generated, read_groups)
        return None if response is UNAVAILABLE else response

    def answer(self, snapshot, group, start, days, generated, today, marks, calendar, *, raw=False):
        query = self._query(group, start, days, today, marks, calendar)
        response = self._try(snapshot, generated, lambda: self._answer(query, generated, raw))
        if response is not UNAVAILABLE:
            return response
        return schedule_payload(
            snapshot, group, start, days, generated,
            bells=snapshot_bells(snapshot), today=today, marks=marks, calendar=calendar,
        )

    def home(self, snapshot, group, start, days, generated, today, calendar, options):
        query = self._query(group, start, days, today, True, calendar)
        query["home"] = options
        response = self._try(snapshot, generated, lambda: self._wire(query, 14_000))
        return None if response is UNAVAILABLE else response

    @staticmethod
    def _query(group, start, days, today, marks, calendar):
        return {
            "group": group, "start": start.isoformat(), "days": days,
            "today": today.isoformat(), "marks": marks, "calendar": calendar or {},
        }

    def _send(self, query):
        self._socket.sendall(json.dumps(query, ensure_ascii=False, separators=(",", ":")).encode() + b"\n")

    def schedule_wire(self, snapshot, group, start, days, generated, today, marks, calendar, options):
        query = self._query(group, start, days, today, marks, calendar)
        query["wire"] = options
        result = self._try(snapshot, generated, lambda: self._wire(query, None))
        return None if result is UNAVAILABLE else result

    def _wire(self, query, limit):
        self._send(query)
        header = json.loads(self._reader.readline(1024))
        length = header["length"]
        if not isinstance(length, int) or length < 0 or (limit is not None and length > limit):
            raise ValueError("неверный размер ответа Rust")
        if header["status"] not in (200, 304, 404, 406, 413):
            raise ValueError("неверный статус ответа Rust")
        body = self._reader.read(length)
        if len(body) != length:
            raise ValueError("оборванный ответ Rust")
        return header, body

    def _answer(self, query, generated, raw):
        self._send(query)
        line = self._reader.readline().rstrip(b"\n")
        if raw:
            if line == b"null":
                return None
            if not (line.startswith(b'{"v":1,') and line.endswith(b"}")):
                raise ValueError("неверный ответ Rust")
            return line
        response = json.loads(line)
        if response is not None and (
            response.get("g") != query["group"]
            or response.get("gen") != _iso(generated)
            or not isinstance(response.get("days"), list)
        ):
            raise ValueError("неверный ответ Rust")
        return response


def group_schedule(request, snapshot, group, start, days, generated, today, marks, *, raw=False):
    source = getattr(request.app.state, "calendar", None)
    calendar = source.states(group) if source is not None else None
    backend = getattr(request.app.state, "native_schedule", None)
    if backend is not None:
        return backend.answer(snapshot, group, start, days, generated, today, marks, calendar, raw=raw)
    return schedule_payload(
        snapshot, group, start, days, generated,
        bells=snapshot_bells(snapshot), today=today, marks=marks, calendar=calendar,
    )
