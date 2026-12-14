"""Запуск Rust-разборщика из службы с прежним снимком и сверкой спорных дней."""

import csv
import datetime as dt
import json
import logging
import subprocess
from dataclasses import asdict
from pathlib import Path
from time import perf_counter

from ..domain.models import SheetTooSmall, SourceFormatChanged
from ..storage.snapshot_store import _from_dict, _to_dict
from .csv_schedule import FULL_SHEET
from .groups import _warn_once
from .teacher_sheet import TeacherPair

log = logging.getLogger(__name__)
_ROOT = Path(__file__).resolve().parents[4]
BINARY = _ROOT / "bin" / "whensclass-parser"
if not BINARY.is_file():
    BINARY = _ROOT / "server/rust-parser/target/release/whensclass-parser"


class ParserUnavailable(RuntimeError):
    """Отказ процесса, при котором служба держит последний принятый снимок."""


def _run(binary, args, data):
    try:
        return subprocess.run([binary, *args], input=data, capture_output=True, check=True, timeout=30)
    except (OSError, subprocess.SubprocessError) as exc:
        raise ParserUnavailable(f"Rust-парсер недоступен ({type(exc).__name__})") from exc


def parse_native(text, sheet_title, gid, limits, around, previous, teacher_pairs, binary):
    evidence = {}
    request = {
        "text": text,
        "sheet_title": sheet_title,
        "gid": gid,
        "limits": asdict(limits),
        "around": around.isoformat() if around else None,
        "previous": _to_dict(previous) if previous is not None else None,
        "request_teacher_pairs": teacher_pairs is not None,
        "teacher_pairs": evidence,
    }
    while True:
        run = _run(binary, [], json.dumps(request, ensure_ascii=False).encode())
        try:
            response = json.loads(run.stdout)
        except ValueError as exc:
            raise ParserUnavailable("Rust вернул некорректный ответ") from exc
        if "teacher_days" not in response:
            break
        days = response["teacher_days"]
        if teacher_pairs is None or not days or any(day in evidence for day in days):
            raise RuntimeError("неверный запрос листа преподавателей")
        for day in days:
            evidence[day] = [
                {"number": p.number, "subject": p.subject, "group": p.group}
                for p in teacher_pairs(dt.date.fromisoformat(day))
            ]

    if "error" in response:
        error = response["error"]
        message = error["message"]
        match error["kind"]:
            case "SheetTooSmall":
                starts = error["starts"]
                raise SheetTooSmall(message, dt.date.fromisoformat(starts) if starts else None)
            case "SourceFormatChanged":
                raise SourceFormatChanged(message)
            case "ValueError":
                raise ValueError(message)
            case "Error":
                raise csv.Error(message)
            case _:
                raise RuntimeError("неизвестный ответ Rust-парсера")
    for warning in run.stderr.decode(errors="replace").splitlines():
        _warn_once(("rust", warning), "%s", warning)
    data = response["snapshot"]
    snapshot = _from_dict(data)
    snapshot.unnamed = {int(col): count for col, count in data["unnamed"].items()}
    snapshot.day_rows = {dt.date.fromisoformat(day): row for day, row in data["day_rows"].items()}
    return snapshot


def parse_group_sheet(
    text, sheet_title, gid, limits=FULL_SHEET, around=None, previous=None, teacher_pairs=None,
):
    started = perf_counter()
    snapshot = parse_native(text, sheet_title, gid, limits, around, previous, teacher_pairs, BINARY)
    log.info("лист %s разобран на Rust за %.3f с", gid, perf_counter() - started)
    return snapshot


def parse_teacher_sheet(text, binary=None):
    run = _run(binary or BINARY, ["--teacher-sheet"], text.encode())
    try:
        pairs = json.loads(run.stdout)
        return [TeacherPair(**(entry | {"day": dt.date.fromisoformat(entry["day"])})) for entry in pairs]
    except (ValueError, KeyError, TypeError) as exc:
        raise ParserUnavailable("Rust не вернул данные листа преподавателей") from exc
