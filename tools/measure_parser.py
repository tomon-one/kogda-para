"""Сравнить время и память двух разборщиков на одном свежем CSV."""

import argparse
import datetime as dt
import hashlib
import json
import logging
import os
import resource
import select
import statistics
import subprocess
import sys
import tempfile
import time
from collections import defaultdict
from pathlib import Path

from whensclass.parser.export import parse_export
from whensclass.parser.native import parse_native
from whensclass.parser.teacher_sheet import parse_teacher_sheet
from whensclass.service.clock import _today
from whensclass.service.refresher import _limits
from whensclass.sources.gsheets import fetch_sheet_csv
from whensclass.storage.snapshot_store import SnapshotStore, _to_dict


def worker(args):
    work = Path(__file__).parent
    store = SnapshotStore(args.state)
    if not store.load():
        raise SystemExit("нет прежнего снимка для сверки")
    evidence = defaultdict(list)
    for i, _ in enumerate(args.teacher_gid):
        days = defaultdict(list)
        for pair in parse_teacher_sheet((work / f"teachers-{i}.csv").read_text()):
            days[pair.day].append(pair)
        for day, pairs in days.items():
            evidence[day].append(pairs)

    def pairs(day):
        matches = evidence[day]
        return matches[0] if len(matches) == 1 else []

    text = (work / "groups.csv").read_bytes().decode()
    common = (
        text, store.snapshot.sheet_title, args.gid, _limits(),
        dt.date.fromisoformat(args.around), store.snapshot, pairs,
    )
    before = cpu_time()
    started = time.perf_counter()
    if args.worker == "Rust":
        snapshot = parse_native(*common, args.binary)
    else:
        snapshot = parse_export(*common)
    elapsed = time.perf_counter() - started
    print(json.dumps({"seconds": elapsed, "cpu": cpu_time() - before}), flush=True)
    data = dict(
        _to_dict(snapshot),
        day_rows={day.isoformat(): row for day, row in snapshot.day_rows.items()},
        unnamed=snapshot.unnamed,
    )
    print(hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest())


def cpu_time():
    usage = [resource.getrusage(who) for who in (resource.RUSAGE_SELF, resource.RUSAGE_CHILDREN)]
    return sum(u.ru_utime + u.ru_stime for u in usage)


def tree_rss(pid):
    proc = Path("/proc") / str(pid)
    try:
        rss = next(
            (int(line.split()[1]) for line in (proc / "status").read_text().splitlines()
             if line.startswith("VmRSS:")),
            0,
        )
        children = (proc / "task" / str(pid) / "children").read_text().split()
    except (FileNotFoundError, ProcessLookupError):
        return 0
    return rss + sum(tree_rss(child) for child in children)


def measure_binary(args):
    store = SnapshotStore(args.state)
    if not store.load():
        raise SystemExit("нет прежнего снимка для сверки")
    text = fetch_sheet_csv(args.gid)
    evidence = defaultdict(list)
    for gid in args.teacher_gid:
        days = defaultdict(list)
        for pair in parse_teacher_sheet(fetch_sheet_csv(gid)):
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
    parser.add_argument("--worker", choices=["Python", "Rust"])
    parser.add_argument("--rust-only", action="store_true")
    args = parser.parse_args()
    logging.disable(logging.CRITICAL)
    if args.worker:
        worker(args)
        return
    if args.rust_only:
        measure_binary(args)
        return
    work = Path(__file__).parent
    os.umask(0o077)
    csv = fetch_sheet_csv(args.gid).encode()
    (work / "groups.csv").write_bytes(csv)
    for i, gid in enumerate(args.teacher_gid):
        (work / f"teachers-{i}.csv").write_bytes(fetch_sheet_csv(gid).encode())
    # Снимок один для всех запусков, даже если в ходе замера служба обновится.
    state = work / "state"
    state.mkdir()
    (state / "snapshot.json").write_bytes((args.state / "snapshot.json").read_bytes())
    results = {"Python": [], "Rust": []}
    for i in range(5):
        for engine in results if i % 2 == 0 else reversed(results):
            cmd = [
                sys.executable, __file__, str(args.binary), str(state), args.gid,
                *args.teacher_gid, "--around", args.around, "--worker", engine,
            ]
            with subprocess.Popen(cmd, stdout=subprocess.PIPE, text=True) as p:
                peak = 0
                while True:
                    peak = max(peak, tree_rss(p.pid))
                    if select.select([p.stdout], [], [], 0.01)[0]:
                        break
                metrics, digest = p.stdout.read().splitlines() if p.wait() == 0 else ("", "")
                if not digest:
                    raise SystemExit(f"проверка {engine} завершилась с ошибкой")
                results[engine].append(dict(json.loads(metrics), digest=digest, rss_mib=peak / 1024))

    digests = {r["digest"] for trials in results.values() for r in trials}
    if len(digests) != 1:
        raise SystemExit("снимки Rust и Python разошлись")
    print(f"Один снимок во всех запусках: {len(csv)} байт CSV, SHA-256 {digests.pop()}")
    for engine, trials in results.items():
        med = {key: statistics.median(r[key] for r in trials) for key in ("seconds", "cpu", "rss_mib")}
        peak = max(r["rss_mib"] for r in trials)
        print(
            f"{engine}: время {med['seconds']:.3f} с, CPU {med['cpu']:.3f} с, "
            f"RSS {med['rss_mib']:.1f} МиБ (макс. {peak:.1f} МиБ)"
        )


if __name__ == "__main__":
    main()
