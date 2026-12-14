"""Сравнить Rust и рабочий Python на сырых CSV. Работает локально, без сети.

server/.venv/bin/python tools/compare_parser.py --fixture server/tests/fixtures/2026-09-02.csv.gz
server/.venv/bin/python tools/compare_parser.py .local/state/history/656498718

Каталоги читаются по времени версии. Предыдущий снимок для двух разборов
одинаков. Версия с архивной пометкой отказа не заменяет принятый снимок.
"""

import argparse
import csv
import datetime as dt
import gzip
import json
import logging
import subprocess
import sys
from collections import defaultdict
from dataclasses import asdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "server/src"))

from whensclass.api.payloads import schedule_payload, teacher_payload
from whensclass.api.published import filling
from whensclass.domain.models import SheetTooSmall, SourceFormatChanged
from whensclass.domain.teachers import build_index
from whensclass.parser.csv_schedule import FIXTURE, FULL_SHEET
from whensclass.parser.export import parse_export
from whensclass.parser.teacher_sheet import parse_teacher_sheet
from whensclass.storage.snapshot_store import _from_dict, _to_dict


def wire(snapshot):
    return dict(
        _to_dict(snapshot),
        day_rows={d.isoformat(): n for d, n in snapshot.day_rows.items()},
        unnamed={str(c): n for c, n in snapshot.unnamed.items()},
    )


def difference(a, b, path=""):
    if isinstance(a, dict) and isinstance(b, dict):
        for key in a.keys() | b.keys():
            if key not in a or key not in b:
                return f"{path}/{key} (отсутствует)"
            if a[key] != b[key]:
                return difference(a[key], b[key], f"{path}/{key}")
    if isinstance(a, list) and isinstance(b, list):
        if len(a) != len(b):
            return f"{path} (длина {len(a)} / {len(b)})"
        for i, (x, y) in enumerate(zip(a, b)):
            if x != y:
                return difference(x, y, f"{path}/{i}")
    return path


def rust_result(text, title, gid, limits, today, previous, binary, evidence):
    request = {
        "text": text,
        "sheet_title": title,
        "gid": gid,
        "limits": asdict(limits),
        "around": today.isoformat() if today else None,
        "previous": wire(previous) if previous is not None else None,
        "teacher_pairs": {
            d.isoformat(): [
                {"number": p.number, "group": p.group, "subject": p.subject}
                for p in pairs
            ]
            for d, pairs in evidence.items()
        },
    }
    run = subprocess.run(
        [binary],
        input=json.dumps(request, ensure_ascii=False).encode(),
        capture_output=True,
        check=True,
    )
    return json.loads(run.stdout)


def restore(data):
    snapshot = _from_dict(data)
    snapshot.unnamed = {int(c): n for c, n in data["unnamed"].items()}
    snapshot.day_rows = {
        dt.date.fromisoformat(d): n for d, n in data["day_rows"].items()
    }
    return snapshot


def check_api(reference, candidate, today):
    generated = dt.datetime.combine(today, dt.time(), dt.UTC)
    indexes = [build_index(s) for s in (reference, candidate)]
    counts = [filling(s) for s in (reference, candidate)]
    contexts = list(zip((reference, candidate), indexes, counts))
    if indexes[0].names != indexes[1].names:
        raise ValueError("расхождение списка преподавателей")
    for group in reference.groups:
        a, b = [
            schedule_payload(s, group.id, today, 14, generated, today=today, counts=c)
            for s, _, c in contexts
        ]
        if a != b:
            raise ValueError(f"расхождение API группы {group.id} {difference(a, b)}")
    for teacher in indexes[0].names:
        a, b = [
            teacher_payload(
                s, index, teacher, today, 14, generated, today=today, counts=c
            )
            for s, index, c in contexts
        ]
        if a != b:
            raise ValueError(f"расхождение API преподавателя {difference(a, b)}")


def compare(
    text, title, gid, limits, today, previous, binary, evidence=None, api=False
):
    evidence = evidence or {}
    try:
        snap = parse_export(
            text, title, gid, limits, today, previous, lambda d: evidence.get(d, [])
        )
        expected = {"snapshot": wire(snap)}
    except (SourceFormatChanged, csv.Error, ValueError) as exc:
        snap = None
        starts = exc.starts if isinstance(exc, SheetTooSmall) else None
        expected = {
            "error": {
                "kind": type(exc).__name__,
                "message": str(exc),
                "starts": starts.isoformat() if starts else None,
            }
        }
    actual = rust_result(text, title, gid, limits, today, previous, binary, evidence)
    if actual != expected:
        raise ValueError(f"расхождение {difference(expected, actual)}")
    if api and snap is not None:
        check_api(snap, restore(actual["snapshot"]), today or snap.dates[0])
    return snap


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("paths", nargs="+", type=Path)
    parser.add_argument(
        "--binary",
        type=Path,
        default=ROOT / "server/rust-parser/target/release/whensclass-parser",
    )
    parser.add_argument(
        "--fixture", action="store_true", help="пороги для маленького листа"
    )
    parser.add_argument(
        "--check-api",
        action="store_true",
        help="сверить выдачу всех групп и преподавателей за 14 дней",
    )
    parser.add_argument(
        "--teacher-sheet",
        action="append",
        type=Path,
        default=[],
        help="CSV преподавателей той же версии книги",
    )
    args = parser.parse_args()
    evidence = defaultdict(list)
    for path in args.teacher_sheet:
        by_day = defaultdict(list)
        for pair in parse_teacher_sheet(path.read_text(encoding="utf-8")):
            by_day[pair.day].append(pair)
        for day, pairs in by_day.items():
            evidence[day].append(pairs)
    evidence = {day: sheets[0] for day, sheets in evidence.items() if len(sheets) == 1}
    logging.disable(logging.CRITICAL)
    files = {}
    for path in args.paths:
        for p in sorted(path.glob("*.csv.gz")) if path.is_dir() else [path]:
            key = p.parent.name, p.name
            if key in files and files[key].read_bytes() != p.read_bytes():
                parser.error(f"разное содержимое одноимённых файлов {p} и {files[key]}")
            files[key] = p
    if not files:
        parser.error("нет входных CSV")
    previous = {}
    accepted = rejected = marked = 0
    for i, ((gid, name), path) in enumerate(sorted(files.items()), 1):
        try:
            today = dt.date.fromisoformat(name[:10])
        except ValueError:
            today = None
        text = (
            gzip.decompress(path.read_bytes()).decode()
            if path.suffix == ".gz"
            else path.read_bytes().decode()
        )
        try:
            snap = compare(
                text,
                "расписание",
                gid,
                FIXTURE if args.fixture else FULL_SHEET,
                today,
                previous.get(gid),
                args.binary,
                evidence,
                args.check_api,
            )
        except (ValueError, subprocess.SubprocessError) as exc:
            sys.exit(f"{i}/{len(files)} {name}: {exc}")
        was_rejected = name.endswith("-rejected.csv.gz")
        accepted += snap is not None
        rejected += snap is None
        marked += was_rejected
        if snap is not None and not was_rejected:
            previous[gid] = snap
        if i % 25 == 0:
            print(f"{i}/{len(files)} совпали", flush=True)
    print(
        f"Совпали {len(files)}: снимков {accepted}, отказов разбора {rejected}, "
        f"исторически отвергнутых {marked}."
    )


if __name__ == "__main__":
    main()
