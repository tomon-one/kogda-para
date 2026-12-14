"""Сравнить три варианта обработки API на одном снимке через изолированные HTTP-процессы."""

import argparse
import gc
import gzip
import hashlib
import http.client
import socket
import statistics
import subprocess
import sys
import tempfile
import time
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace

import uvicorn
from fastapi import FastAPI

from whensclass.api.native_schedule import NativeSchedule
from whensclass.api.routes import router
from whensclass.main import NegotiatedGZip
from whensclass.storage.snapshot_store import SnapshotStore


class UnixHTTP(http.client.HTTPConnection):
    def connect(self):
        self.sock = socket.socket(socket.AF_UNIX)
        self.sock.settimeout(self.timeout)
        self.sock.connect(self.host)


def rss_kib(pid):
    stats = (Path("/proc") / str(pid) / "status").read_text()
    return next(int(line.split()[1]) for line in stats.splitlines() if line.startswith("VmRSS:"))


def worker(args):
    store = SnapshotStore(args.state)
    if not store.load():
        raise SystemExit("снимок не загрузился")
    app = FastAPI()
    app.add_middleware(NegotiatedGZip, minimum_size=500)
    app.include_router(router)
    app.state.store = store
    app.state.refresher = SimpleNamespace(
        status="ok", failing_since=None, last_error=None, checked_at=store.generated,
    )
    backend = NativeSchedule(args.worker.parent, args.binary) if args.mode != "Python" else None
    app.state.native_schedule = backend
    app.state.native_home = args.mode == "Rust"

    @app.get("/bench/ready")
    def ready():
        # Вызывается после прогрева. Считаем успешным замер только с живым Rust.
        gc.collect()
        if backend is None:
            return 0
        if backend._snapshot is None or backend._process is None or backend._process.poll() is not None:
            return -1
        return backend._process.pid

    try:
        uvicorn.run(app, uds=str(args.worker), access_log=False, log_level="warning")
    finally:
        if backend is not None:
            backend.close()


def bench(binary, tmp, mode):
    sock = tmp / "api.sock"
    sock.unlink(missing_ok=True)
    argv = [
        sys.executable, __file__, str(binary), str(tmp / "state"),
        "--worker", str(sock), "--mode", mode,
    ]
    with subprocess.Popen(argv) as process:
        try:
            with closing(UnixHTTP(str(sock), timeout=5)) as conn:
                for _ in range(100):
                    if sock.is_socket() or process.poll() is not None:
                        break
                    time.sleep(0.05)
                paths = {
                    (api, days): f"/{api}/gd-1126?days={days}&marks=1"
                    for api in ("v1/schedule", "v2/home") for days in (1, 14)
                }

                def get(path):
                    before = time.perf_counter()
                    conn.request("GET", path, headers={"Accept-Encoding": "gzip"})
                    response = conn.getresponse()
                    content = response.read()
                    elapsed = (time.perf_counter() - before) * 1000
                    if response.status != 200:
                        raise RuntimeError(f"{path}: HTTP {response.status}")
                    return elapsed, content, response.getheader("ETag"), response.getheader("Content-Encoding")

                cold = get(next(iter(paths.values())))[0]
                for _ in range(80):
                    native_pid = int(get("/bench/ready")[1])
                    if native_pid >= 0:
                        break
                    time.sleep(0.05)
                if native_pid < 0:
                    raise RuntimeError("Rust не обслужил запрос")
                samples = {}
                fingerprints = {}
                def memory():
                    return rss_kib(process.pid) + (rss_kib(native_pid) if native_pid else 0)

                peak = memory()
                for key, path in paths.items():
                    latencies = []
                    for i in range(60):
                        elapsed, content, etag, encoding = get(path)
                        latencies.append(elapsed)
                        if not i % 10:
                            peak = max(peak, memory())
                        raw = gzip.decompress(content) if encoding == "gzip" else content
                        fingerprint = etag, hashlib.sha256(raw).hexdigest()
                        if fingerprints.setdefault(key, fingerprint) != fingerprint:
                            raise RuntimeError(f"{path}: ответ изменился в серии")
                    samples[key] = latencies
                if int(get("/bench/ready")[1]) != native_pid:
                    raise RuntimeError("Rust недоступен после прогона")
                return samples, fingerprints, peak / 1024, cold
        finally:
            process.terminate()
            try:
                process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=Path)
    parser.add_argument("state", type=Path)
    parser.add_argument("--scratch", type=Path)
    parser.add_argument("--previous", type=Path, help="прежний Rust-бинарник с поддержкой v2")
    parser.add_argument("--worker", type=Path)
    parser.add_argument("--mode", choices=["Python", "Hybrid", "Rust"], default="Python")
    args = parser.parse_args()
    if args.worker is not None:
        worker(args)
        return
    with tempfile.TemporaryDirectory(dir=args.scratch or args.state, prefix="bench-") as directory:
        tmp = Path(directory).resolve()
        state = tmp / "state"
        state.mkdir()
        (state / "snapshot.json").write_bytes((args.state / "snapshot.json").read_bytes())
        results = {"Python": [], "Hybrid": [], "Rust": []}
        if args.previous:
            results = {"Python": [], "Rust-before": [], "Rust": []}
        for mode in (*results, *reversed(results)):
            if mode == "Rust-before":
                run = bench(args.previous, tmp, "Rust")
            else:
                run = bench(args.binary, tmp, mode)
            results[mode].append(run)
        hashes = [hashes for runs in results.values() for _, hashes, _, _ in runs]
        if any(other != hashes[0] for other in hashes):
            raise SystemExit("отличаются тела или ETag ответов")
        for engine, runs in results.items():
            rss = statistics.median(r[2] for r in runs)
            cold = statistics.median(r[3] for r in runs)
            print(f"{engine}: пик RSS при серии {rss:.1f} МиБ, первый запрос {cold:.1f} мс")
            for api, days in hashes[0]:
                values = sorted(x for r, *_ in runs for x in r[api, days])
                p95 = values[(len(values) * 95 + 99) // 100 - 1]
                print(f"{api} {days} {len(values)} p50={statistics.median(values):.3f} мс p95={p95:.3f} мс")


if __name__ == "__main__":
    main()
