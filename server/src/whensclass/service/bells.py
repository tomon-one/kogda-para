"""Расписание звонков для API и планировщика.

Общая сетка соответствует объявлению колледжа. Если в листе задано особое время,
например сокращённые пары перед праздником, приоритет у звонков из снимка.
"""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path

from ..domain.models import Snapshot

# Эту же сетку и границы сессии Rust включает в бинарник при сборке.
_TABLE = json.loads((Path(__file__).parents[1] / "domain/timetable.json").read_text("utf-8"))
BELLS: dict[str, list[str]] = _TABLE["bells"]
NEW_BELLS_FROM = date.fromisoformat(_TABLE["new_bells_from"])
NEW_BELLS: dict[str, list[str]] = _TABLE["new_bells"]
WINTER_SESSION_START = date.fromisoformat(_TABLE["session_start"])
WINTER_SESSION_END = date.fromisoformat(_TABLE["session_end"])
WINTER_BREAK_END = date.fromisoformat(_TABLE["break_end"])


def bells_on(day: date) -> dict[str, list[str]]:
    return NEW_BELLS if day >= NEW_BELLS_FROM else BELLS


def snapshot_bells(snapshot: Snapshot) -> dict[str, list[str]]:
    return bells_on(min(snapshot.dates, default=date.min))


def own_bells(
    snapshot: Snapshot, day: date, usual: dict[str, list[str]] | None = None
) -> dict[str, list[str]] | None:
    """Возвращает сетку звонков дня целиком при любом отличии от обычной, иначе None.

    Клиент заменяет обычную сетку на этот день.
    """
    usual = bells_on(day) if usual is None else usual
    grid = snapshot.bells.get(day, bells_on(day))
    if not grid or all(usual.get(number) == span for number, span in grid.items()):
        return None
    return grid
