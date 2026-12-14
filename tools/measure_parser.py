"""Измерить скорость и пиковую память Rust-разборщика на свежем CSV."""

import argparse
import json
import logging
import statistics
import subprocess
import sys
import tempfile
from collections import defaultdict
from pathlib import Path

from whensclass.parser.native import parse_teacher_sheet
from whensclass.service.clock import _today
from whensclass.sources.gsheets import fetch_sheet_csv
from whensclass.storage.snapshot_store import SnapshotStore, _to_dict


def measure_binary(args):
    store = SnapshotStore(args.state)
    if not store.load():
        raise SystemExit("нет прежнего снимка для сверки")
    text = fetch_sheet_csv(args.gid)
    evidence = defaultdict(list)
    for gid in args.teacher_gid:
        days = defaultdict(list)
        for pair in parse_teacher_sheet(fetch_sheet_csv(gid), args.binary):
            days[pair.day.isoformat()].append(
                {"number": pair.number, "subject": pair.subject, "group": pair.group},
            )
        for day, pairs in days.items():
            evidence[day].append(pairs)

    # wait4 снимает точный пик RSS дочернего процесса. Отдельный лёгкий
    # запускатель нужен, чтобы fork не унаследовал память подготовки JSON.
    runner = """
import json, os, sys, time
binary = sys.argv[1]
started = time.perf_counter()
pid = os.posix_spawn(binary, [binary], os.environ, file_actions=[
    (os.POSIX_SPAWN_DUP2, int(sys.argv[2]), 1),
])
_, status, usage = os.wait4(pid, 0)
if status:
    raise SystemExit(f"Rust завершился со статусом {os.waitstatus_to_exitcode(status)}")
print(json.dumps([time.perf_counter() - started, usage.ru_utime + usage.ru_stime, usage.ru_maxrss / 1024]))
"""
    trials = []
    with (
        tempfile.TemporaryFile(mode="w+", encoding="utf-8", dir=Path.cwd()) as source,
        tempfile.TemporaryFile(dir=Path.cwd()) as output,
    ):
        json.dump({
            "text": text,
            "sheet_title": store.snapshot.sheet_title,
            "gid": args.gid,
            "around": args.around,
            "previous": _to_dict(store.snapshot),
            "teacher_pairs": {
                day: sheets[0] for day, sheets in evidence.items() if len(sheets) == 1
            },
        }, source, ensure_ascii=False)
        for _ in range(5):
            source.seek(0)
            output.seek(0)
            output.truncate()
            measured = subprocess.run(
                [sys.executable, "-c", runner, str(args.binary), str(output.fileno())],
                stdin=source, pass_fds=(output.fileno(),), capture_output=True, check=True,
                timeout=60, text=True,
            )
            trials.append(json.loads(measured.stdout))
        output.seek(0)
        data = json.load(output)
    snapshot = data.get("snapshot")
    if snapshot is None:
        raise SystemExit("Rust не вернул снимок")
    print(f"CSV {len(text.encode())} байт, снимок {len(snapshot['groups'])} групп")
    for seconds, cpu, rss in trials:
        print(f"Rust: {seconds:.3f} с, CPU {cpu:.3f} с, пик RSS {rss:.1f} МиБ")
    seconds, cpu, rss = map(statistics.median, zip(*trials))
    print(f"Медиана: {seconds:.3f} с, CPU {cpu:.3f} с, пик RSS {rss:.1f} МиБ")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=Path)
    parser.add_argument("state", type=Path)
    parser.add_argument("gid")
    parser.add_argument("teacher_gid", nargs="*")
    parser.add_argument("--around", default=_today().isoformat())
    # Сохранён для вызовов старых команд замера.
    parser.add_argument("--rust-only", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args()
    logging.disable(logging.CRITICAL)
    measure_binary(args)


if __name__ == "__main__":
    main()
