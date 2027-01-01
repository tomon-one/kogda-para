"""Расписание пересдач, замены преподавателей и заседания комиссий.

Свободные формулировки времени и кабинета («в течение дня», «по расписанию
занятий») сохраняются дословно. Таблица замен помогает найти пересдачу
по имени исходного преподавателя. Комиссии сгруппированы по направлениям
и датам заседаний.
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
    # Если даты распознать не удалось, отображается исходный текст.
    slots: list[Slot] = field(default_factory=list)
    commission: bool = False


@dataclass
class Redirect:
    """Для пересдач у `teachers` в `to` указан другой преподаватель или кабинет."""

    to: str
    teachers: list[str] = field(default_factory=list)


@dataclass
class Retakes:
    title: str
    rows: list[Retake]
    redirects: list[Redirect]
    # Последний день пересдач на листе. Без дат в строке и месяца в заголовке он неизвестен.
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
