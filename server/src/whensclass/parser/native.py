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
from .export import parse_export
from .teacher_sheet import TeacherPair
from .teacher_sheet import parse_teacher_sheet as parse_teacher_python

log = logging.getLogger(__name__)
BINARY = Path(__file__).resolve().parents[4] / "bin" / "whensclass-parser"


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
        run = subprocess.run(
            [binary],
            input=json.dumps(request, ensure_ascii=False).encode(),
            capture_output=True,
            check=True,
            timeout=30,
        )
        response = json.loads(run.stdout)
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
    data = response["snapshot"]
    snapshot = _from_dict(data)
    snapshot.unnamed = {int(col): count for col, count in data["unnamed"].items()}
    snapshot.day_rows = {dt.date.fromisoformat(day): row for day, row in data["day_rows"].items()}
    return snapshot


def parse_group_sheet(
    text, sheet_title, gid, limits=FULL_SHEET, around=None, previous=None, teacher_pairs=None,
):
    args = (text, sheet_title, gid, limits, around, previous, teacher_pairs)
    if BINARY.is_file():
        started = perf_counter()
        try:
            snapshot = parse_native(*args, BINARY)
        except (SourceFormatChanged, csv.Error, ValueError):
            # Отказы формата сверяются с рабочим Python, прежде чем отложить лист.
            log.info("Rust отклонил лист %s, сверяю отказ", gid)
        except (OSError, subprocess.SubprocessError, KeyError, TypeError, RuntimeError) as exc:
            log.warning("Rust-парсер недоступен для листа %s (%s), использую Python", gid, type(exc).__name__)
        else:
            log.info("лист %s разобран на Rust за %.3f с", gid, perf_counter() - started)
            return snapshot
    return parse_export(*args)

def parse_teacher_sheet(text):
    if BINARY.is_file():
        try:
            run = subprocess.run([BINARY, "--teacher-sheet"], input=text.encode(),
                                 capture_output=True, check=True, timeout=30)
            return [TeacherPair(**(entry | {"day": dt.date.fromisoformat(entry["day"])}))
                    for entry in json.loads(run.stdout)]
        except (OSError, ValueError, TypeError, KeyError, subprocess.SubprocessError) as exc:
            log.warning("Сверяю лист преподавателей через Python (%s)", type(exc).__name__)
    return parse_teacher_python(text)
