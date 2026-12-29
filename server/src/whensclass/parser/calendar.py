"""Календарный график: сессия, каникулы и практика по неделям.

Лист «Календарный график» колледжа — строки групп, столбцы недель: сверху
месяц, номер недели и диапазон дат («7-13»). В клетке — что у группы на этой
неделе: пусто — обычное обучение, `::` — сессия, `=` — каникулы, `УП` и `ПП` —
практика. Остальное (`Дфз` — зачёт на обычном занятии, `Х`, `Δ`, `III`, `*`)
днём не помечаем: в приложении от этого зависело бы «пар нет», а оно неверно.

Строка — диапазон групп («БП-926/1-4»), раскрываем по списку групп из
расписания. Незнакомый знак или группа не в списке — в журнал и мимо: график
не может валить расписание.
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
