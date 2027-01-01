"""Проверяет обработку архивных версий листа в локальном экземпляре Refresher.

Состояние хранится во временном каталоге. Сетевые запросы, запись в архив
и отправка уведомлений отключены.

    server/.venv/bin/python tools/replay.py chain
    server/.venv/bin/python tools/replay.py chain --since 2026-09-20 --until 2026-09-22
    server/.venv/bin/python tools/replay.py one ИЗМЕНЁННЫЙ.csv --prev ВЕРСИЯ.csv.gz [--today 2026-09-24]

chain сравнивает каждую версию с последним принятым снимком и выводит
решение, причину, даты листа и опубликованный период (cov).
one сравнивает один файл со снимком из --prev. Дата по умолчанию берётся из имени --prev.

Путь к архиву задаёт WHENSCLASS_ARCHIVE, по умолчанию это .local/state/history.
Файлы <gid>/<дата>-<время>-<хеш>[-rejected].csv.gz датированы по Новосибирску.
Причина отказа хранится рядом в файле .txt.
"""

from __future__ import annotations

import argparse
import atexit
import datetime as dt
import gzip
import logging
import pathlib
import shutil
import sys
import tempfile

REPO = pathlib.Path.cwd()
sys.path.insert(0, str(REPO / "server" / "src"))

from whensclass.api.published import published
from whensclass.service import alerts
from whensclass.service import refresher as refresher_mod
from whensclass.sources import gsheets, sheet_index
from whensclass.storage import history, snapshot_store


def _archive() -> pathlib.Path:
    import os

    chosen = os.environ.get("WHENSCLASS_ARCHIVE")
    if chosen:
        return pathlib.Path(chosen)
    return REPO / ".local" / "state" / "history"


ARCHIVE = _archive()
GID = "656498718"
TITLE = "расписание групп 01.-19.09"

SENT: list[tuple[str, str]] = []


def read(path: pathlib.Path) -> str:
    if path.suffix == ".gz":
        return gzip.open(path, "rt", encoding="utf-8").read()
    return path.read_text("utf-8")


def stamp(path: pathlib.Path) -> tuple[dt.date, str]:
    """Дата и время версии из имени файла: 2026-09-24-1200-… -> (24.09, 12:00)."""
    name = path.name
    return dt.date.fromisoformat(name[:10]), f"{name[11:13]}:{name[13:15]}"


# Снимки могут занимать гигабайты, поэтому для них нужен диск, а не tmpfs.
SCRATCH = REPO / ".local" / "scratch" / "replay"


class Bench:
    """Изолированный экземпляр службы с одним листом из переданного текста."""

    def __init__(self) -> None:
        SCRATCH.mkdir(mode=0o700, parents=True, exist_ok=True)
        # После аварийного завершения atexit может не выполниться. Убираем каталоги старше часа.
        for old in SCRATCH.glob("replay-*"):
            try:
                if dt.datetime.now().timestamp() - old.stat().st_mtime > 3600:
                    shutil.rmtree(old, ignore_errors=True)
            except OSError:
                pass
        self.state = pathlib.Path(tempfile.mkdtemp(prefix="replay-", dir=SCRATCH))
        atexit.register(shutil.rmtree, self.state, ignore_errors=True)
        self.text = ""
        sheet_index.resolve_window = lambda today, days, state_dir, deep=False, *, downloaded=None: [(TITLE, GID)]
        sheet_index.list_sheets = lambda max_age=None: []
        gsheets.fetch_sheet_csv = lambda gid=None, title=None, if_digest=None: self.text
        history.archive = lambda *a, **k: None

        def notify(kind, text, force=False, good=False, **_):
            SENT.append((kind, text))
            return True

        alerts.notify = notify
        alerts.forget = lambda kind: None
        alerts.remember = lambda kind, at: None
        refresher_mod.alerts = alerts
        self.store = snapshot_store.SnapshotStore(self.state)
        self.service = refresher_mod.Refresher(self.store, self.state)

    def feed(self, text: str, today: dt.date) -> dict:
        self.text = text
        before = self.store.snapshot
        SENT.clear()
        updated = self.service.refresh(today=today)
        snap = self.store.snapshot
        out = {
            "decision": "принят" if updated else ("отвергнут" if self.service.status != "ok" else "без изменений"),
            "status": self.service.status,
            "error": self.service.last_error if not updated else None,
            "alerts": [k for k, _ in SENT],
        }
        if snap is not None:
            shown = published(snap, today)
            out["sheet"] = f"{snap.dates[0]}..{snap.dates[-1]}" if snap.dates else "-"
            out["cov"] = f"{shown[0]}..{shown[-1]}" if shown else "-"
            out["groups"] = len(snap.groups)
            out["lessons"] = snap.total_lessons()
        out["changed"] = snap is not before
        return out


def show(label: str, result: dict) -> None:
    line = f"{label}  {result['decision']:<13} {result['status']:<5}"
    if "sheet" in result:
        line += f" лист {result['sheet']} cov {result['cov']} групп {result['groups']} пар {result['lessons']}"
    if result["alerts"]:
        line += f" тревоги {','.join(result['alerts'])}"
    print(line)
    if result["error"]:
        print(f"    причина: {result['error'][:300]}")


def chain(args) -> None:
    files = sorted(p for p in (ARCHIVE / GID).glob("*.csv.gz"))
    bench = Bench()
    for path in files:
        day, time = stamp(path)
        if args.since and day < args.since or args.until and day > args.until:
            continue
        label = f"{day} {time} {'R' if 'rejected' in path.name else ' '}"
        show(label, bench.feed(read(path), day))


def one(args) -> None:
    prev = pathlib.Path(args.prev)
    today = args.today or stamp(prev)[0]
    bench = Bench()
    base = bench.feed(read(prev), today)
    show(f"прежний {prev.name[:15]}", base)
    show(f"проверяемый {pathlib.Path(args.csv).name}", bench.feed(read(pathlib.Path(args.csv)), today))


def main() -> None:
    logging.basicConfig(level=logging.ERROR, format="    журнал: %(levelname)s %(message)s")
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("chain")
    c.add_argument("--since", type=dt.date.fromisoformat)
    c.add_argument("--until", type=dt.date.fromisoformat)
    o = sub.add_parser("one")
    o.add_argument("csv")
    o.add_argument("--prev", required=True)
    o.add_argument("--today", type=dt.date.fromisoformat)
    args = ap.parse_args()
    {"chain": chain, "one": one}[args.cmd](args)


if __name__ == "__main__":
    main()
