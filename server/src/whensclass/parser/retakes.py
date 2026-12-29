"""Лист пересдач: кто из преподавателей когда и где принимает долги.

Обычный график ведётся по преподавателям, без групп и предметов: даты,
время и кабинет — свободным текстом («12-23.10», «в течение дня», «по
расписанию занятий»). Текст отдаётся как есть: любое толкование здесь
разошлось бы с тем, что человек увидит, открыв таблицу.

Под основной таблицей — вторая: у кого из преподавателей долги принимает
другой («обращаться к … по расписанию»). Она нужна поиску: человек ищет того,
у кого должен, а принимать будет другой.
Отдельный блок комиссий ведётся по направлениям и датам заседаний.
"""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass, field

from ..domain.models import SourceFormatChanged
from .native import parse_auxiliary


@dataclass
class Slot:
    """Дни пересдачи: с `start` по `end` включительно (один день — равны) и время."""

    start: dt.date
    end: dt.date
    time: str


@dataclass
class Retake:
    teacher: str
    dates: str
    time: str
    room: str
    # Даты, разобранные из текста; пусто — текст не разобрался, показывать как есть.
    slots: list[Slot] = field(default_factory=list)
    commission: bool = False


@dataclass
class Redirect:
    """Долги преподавателей `teachers` принимает `to` (человек или кабинет)."""

    to: str
    teachers: list[str] = field(default_factory=list)


@dataclass
class Retakes:
    title: str
    rows: list[Retake]
    redirects: list[Redirect]
    # Последний день листа: позже него пересдач по нему нет. None — не знаем
    # (у строки нет ни одной даты, а в заголовке нет месяца).
    last: dt.date | None = None


def _title_months(title: str) -> list[tuple[int, int]]:
    return [(y, m) for y, m in parse_auxiliary("--retakes", {"months": title})]


def _anchor(title: str, today: dt.date) -> dt.date:
    return dt.date.fromisoformat(parse_auxiliary("--retakes", {"anchor": {
        "title": title, "today": today.isoformat(),
    }}))


def _slots(items) -> list[Slot]:
    return [Slot(dt.date.fromisoformat(s["start"]), dt.date.fromisoformat(s["end"]), s["time"]) for s in items]


def parse_slots(dates: str, time: str, today: dt.date) -> list[Slot]:
    return _slots(parse_auxiliary("--retakes", {"slots": {
        "dates": dates, "time": time, "today": today.isoformat(),
    }}))


def parse_retakes(text: str, today: dt.date | None = None) -> Retakes:
    try:
        result = parse_auxiliary("--retakes", {"sheet": {
            "text": text, "today": (today or dt.date.today()).isoformat(),
        }})
    except ValueError as exc:
        raise SourceFormatChanged(str(exc)) from exc
    return Retakes(
        result["title"],
        [Retake(r["teacher"], r["dates"], r["time"], r["room"], _slots(r["slots"]), r["commission"])
         for r in result["rows"]],
        [Redirect(**r) for r in result["redirects"]],
        dt.date.fromisoformat(result["last"]) if result["last"] else None,
    )
