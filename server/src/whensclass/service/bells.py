"""Расписание звонков.

Обычная сетка — здесь, а не в приложении: поправить время на сервере — правка
и выкладка службы, а обновление APK у всех одногруппников — история на неделю.
Сетка — с официальной картинки колледжа. Планировщик учитывает время из снимка
при каждой проверке.

День со своими звонками (сокращённые пары перед праздником) колледж пишет в
листе: время под номером каждой пары. Разбор кладёт его в снимок, а отсюда
берётся, чем день отличается от обычного.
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
    """Звонки дня, если в листе они не такие, как в обычной сетке; иначе None.

    Сетка дня целая — время каждой пары, что стоит в листе в этот день: она
    заменяет обычную, а не дополняет её.
    """
    usual = bells_on(day) if usual is None else usual
    grid = snapshot.bells.get(day, bells_on(day))
    if not grid or all(usual.get(number) == span for number, span in grid.items()):
        return None
    return grid
