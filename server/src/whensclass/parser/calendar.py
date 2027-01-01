"""Календарный график по группам и неделям.

Столбец задаёт месяц, номер недели и даты, строка — группу или диапазон
вроде «БП-926/1-4». Диапазоны раскрываются по списку групп из расписания.

`::` обозначает сессию, `=` каникулы, `УП` и `ПП` практику. Остальные знаки
могут относиться к отдельным занятиям, например `Дфз` к зачёту. Для них
нет пометки на весь день. Неизвестные знаки и группы фиксируются в журнале.
"""

from __future__ import annotations

import datetime as dt
import logging
from dataclasses import dataclass

from .native import parse_auxiliary

log = logging.getLogger(__name__)

SESSION = "session"
HOLIDAYS = "holidays"
PRACTICE = "practice"

_seen_marks: set[str] = set()


@dataclass(frozen=True)
class Week:
    """Столбец листа: неделя с `start` по `end` включительно (первая бывает неполной)."""

    number: int
    start: dt.date
    end: dt.date


def week_columns(rows: list[list[str]], today: dt.date | None = None) -> list[tuple[int, Week]]:
    columns = parse_auxiliary("--calendar", {"weeks": {"rows": rows, "today": (today or dt.date.today()).isoformat()}})
    return [(col, Week(w["number"], dt.date.fromisoformat(w["start"]), dt.date.fromisoformat(w["end"])))
            for col, w in columns]


def weeks(rows: list[list[str]], today: dt.date | None = None) -> list[Week]:
    return [week for _, week in week_columns(rows, today)]


def expand(designation: str, known: set[str]) -> list[str]:
    return parse_auxiliary("--calendar", {"expand": {"name": designation, "known": list(known)}})


def parse(
    csv_text: str,
    known: set[str],
    today: dt.date | None = None,
) -> dict[str, dict[str, str]]:
    """Группа → день (ISO) → состояние. Незнакомые знаки — в журнал, день не помечен."""
    result = parse_auxiliary("--calendar", {"sheet": {
        "text": csv_text, "known": list(known), "today": (today or dt.date.today()).isoformat(),
    }})
    if result["missing_weeks"]:
        log.warning("график: в листе нет недель — пропускаю")
    for mark in result["marks"]:
        if mark not in _seen_marks:
            _seen_marks.add(mark)
            log.warning("график: незнакомый знак %r — день не помечен", mark)
    if result["unknown"]:
        log.info("график: %d строк не нашлось в расписании", result["unknown"])
    return result["states"]
