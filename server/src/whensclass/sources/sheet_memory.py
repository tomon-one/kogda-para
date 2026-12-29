"""Память поиска листов: какой лист какие даты покрывает и на какой день листа нет.

Обе — на диске в каталоге состояния: искать по книге дорого (кандидат — лист в
мегабайт и больше), а набор листов пересобирается часто.
"""

from __future__ import annotations

import datetime as dt
import json
import logging
import pathlib

from ..parser.native import parse_auxiliary
from ..storage.atomic import write_json

log = logging.getLogger(__name__)


class SheetIndex:
    """Помнит, какой лист какие даты покрывает, чтобы не искать каждый раз."""

    def __init__(self, state_dir: pathlib.Path):
        self.path = state_dir / "sheet_index.json"
        self.known: dict[str, dict] = {}
        self._load()

    def _load(self) -> None:
        try:
            data = json.loads(self.path.read_text("utf-8"))
            if isinstance(data, dict):
                self.known = {k: v for k, v in data.items() if isinstance(v, dict)}
        except (OSError, ValueError):
            self.known = {}

    def save(self, known: dict[str, dict] | None = None) -> None:
        if known is not None:
            self.known = known
        # Память поиска — подсказка, а не данные: диск не записал её — поиск
        # всё равно отдаёт найденный лист, а не роняет заход как «сеть».
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            write_json(self.path, self.known, indent=1)
        except OSError as exc:
            log.warning("память поиска листов не записалась: %s", exc)

    def remember(self, title: str, gid: str | None, first: dt.date, last: dt.date) -> None:
        self.save(parse_auxiliary("--sheets", {"known": self.known, "remember": {
            "title": title, "gid": gid, "from": first.isoformat(), "to": last.isoformat(),
            "probed": dt.date.today().isoformat(),
        }}))

    def shorten(self, day, sheets, places) -> None:
        if not self.known:
            return
        known = parse_auxiliary("--sheets", {"known": self.known, "shorten": {
            "day": day.isoformat(), "probed": dt.date.today().isoformat(),
            "sheets": sheets, "places": {d.isoformat(): place.gid for d, place in places.items()},
        }})
        if known != self.known:
            self.save(known)

    def _pick(self, day, which, until=None):
        if not self.known:
            return None
        found = parse_auxiliary("--sheets", {"known": self.known, "pick": {
            "day": day.isoformat(), "which": which, "until": until.isoformat() if until else None,
        }})
        return tuple(found) if found else None

    def nearest(self, day: dt.date) -> tuple[str, str | None] | None:
        return self._pick(day, "nearest")

    def following(self, after: dt.date, until: dt.date | None = None) -> tuple[str, str | None] | None:
        return self._pick(after, "following", until)

    def covering(self, day: dt.date) -> tuple[str, str | None] | None:
        return self._pick(day, "covering")

    def window(self, start, until, deep, lost, missing):
        recent = not deep and _recent_miss(self.path.parent, start)
        if not self.known and not recent:
            return [], start
        plan = parse_auxiliary("--sheets", {"known": self.known, "window": {
            "start": start.isoformat(), "until": until.isoformat(), "deep": deep,
            "recent_miss": recent, "lost": lost, "missing": missing,
        }})
        self.known = plan["known"]
        day = plan["search"]
        return [tuple(s) for s in plan["selected"]], dt.date.fromisoformat(day) if day else None


def _active_misses(state_dir: pathlib.Path, add: dt.date | None = None) -> dict[str, str]:
    try:
        data = json.loads((state_dir / "sheet_misses.json").read_text("utf-8"))
    except (OSError, ValueError):
        data = {}
    if not isinstance(data, dict):
        data = {}
    if not data and add is None:
        return {}
    return parse_auxiliary("--sheets", {"misses": {
        "entries": data, "now": dt.datetime.now(dt.UTC).isoformat(),
        "add": add.isoformat() if add else None,
    }})


def _recent_miss(state_dir: pathlib.Path, day: dt.date) -> bool:
    return day.isoformat() in _active_misses(state_dir)


def _remember_miss(state_dir: pathlib.Path, day: dt.date) -> None:
    misses = _active_misses(state_dir, add=day)
    try:
        write_json(state_dir / "sheet_misses.json", misses)
    except OSError as exc:
        log.warning("память о ненайденном листе не записалась: %s", exc)
