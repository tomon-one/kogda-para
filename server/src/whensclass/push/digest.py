"""Вечерняя сводка о первой паре следующего дня.

Для сводки нужен прочитанный день с занятиями из того же ответа, который получает клиент.
"""

from __future__ import annotations

import datetime as dt

# Время сводки в минутах с полуночи по часам колледжа. Ноль отключает сводку.
DIGEST_MIN = 16 * 60
DIGEST_MAX = 23 * 60 + 59
DEFAULT_DIGEST = 20 * 60


def evening(today: dt.date) -> bool:
    """Субботняя сводка не нужна, поскольку по воскресеньям занятий нет."""
    return (today + dt.timedelta(days=1)).weekday() != 6


def text(payload: dict | None, day_date: dt.date, *, is_today: bool = False) -> tuple[str, str] | None:
    """Заголовок и текст сводки или None, если нет прочитанного дня с занятиями."""
    if not isinstance(payload, dict):
        return None
    day = next((d for d in payload.get("days", []) if d.get("d") == day_date.isoformat()), None)
    if day is None or day.get("un"):
        return None
    bells = day.get("bl") or payload.get("bells") or {}
    lessons = [lesson for lesson in day.get("l", []) if not lesson.get("x")]
    if not lessons:
        return None

    def start(lesson: dict) -> str | None:
        range_ = bells.get(str(lesson.get("n"))) or []
        return range_[0] if range_ else None

    # Приоритет у самого раннего времени начала. Если время неизвестно, сравниваются номера.
    first = min(lessons, key=lambda lesson: (start(lesson) or "99:99", lesson.get("n", 0)))
    parts = [
        (first.get("sn") or first.get("s") or "").strip(),
        start(first) or "",
        _place(first) or "",
    ]
    body = ", ".join(part for part in parts if part)
    when = "Сегодня" if is_today else "Завтра"
    return f"{when} к {first.get('n')}-й паре", body


def _place(lesson: dict) -> str | None:
    """«ауд. 214», «онлайн»; пусто у пары без места."""
    room = (lesson.get("r") or "").strip()
    online = bool(lesson.get("o")) or (lesson.get("u") and not room)
    if online:
        return "онлайн · " + room if room else "онлайн"
    if not room or room in ("0", "1"):
        return None
    return "ауд. " + room
