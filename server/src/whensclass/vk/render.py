"""Текст ответа бота ВКонтакте.

Сборка — только из существующего `schedule_payload`: те же звонки, пометки
непрочитанного и границы выложенного, что отдаёт API. Своих правил о том, что
показывать, здесь нет — только раскладка по строкам сообщения.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date, datetime, timedelta

from ..api.payloads import schedule_payload
from ..domain.models import GroupRef, Snapshot
from ..parser.calendar import HOLIDAYS, PRACTICE, SESSION
from ..service.bells import BELLS

# Одно сообщение ВКонтакте — не больше 4096 знаков.
MESSAGE_LIMIT = 4096

WEEKDAYS = ("пн", "вт", "ср", "чт", "пт", "сб", "вс")

SOURCE_LINE = "Источник: kogda-para-nsk.ru"

HELP_TEXT = (
    "Напишите группу, например «ИСП-924/2», чтобы увидеть пары на сегодня и завтра.\n"
    "Для расписания преподавателя напишите фамилию или часть имени.\n"
    "Для поиска напишите «аудитория 305» "
    "или «пересдачи Фамилия»."
)

AMBIGUOUS_PREFIX = "Найдено несколько групп — уточните:"
MANY_TEXT = "Найдено слишком много групп — напишите точнее."
DAY_STATES = {PRACTICE: "Практика", SESSION: "Сессия", HOLIDAYS: "Каникулы"}
EXAM_MARK = re.compile(r"(?:^|[\s(])экзамен\)?\s*$", re.IGNORECASE)
UPCOMING_DAYS = 14

# Приветствия, на которые отвечают инструкцией, а не поиском группы.
_GREETINGS = {"начать", "start", "расписание", "пары"}


def normalize(text: str) -> str:
    """Ключ для сравнения: строчные, ё -> е, не-буквенно-цифровое -> «-».

    «исп 924 2» и имя «ИСП-924/2» сходятся к одному ключу. Кириллица и
    латиница остаются разными — их сравнивают отдельно по id и по name.
    """
    out = []
    for ch in text.strip().lower():
        ch = "е" if ch == "ё" else ch
        out.append(ch if ch.isalnum() else "-")
    return re.sub(r"-{2,}", "-", "".join(out)).strip("-")


def is_subgroup_choice(text: str) -> bool:
    stripped = text.strip()
    return stripped.startswith("/") and stripped[1:].isdecimal()


@dataclass(frozen=True)
class Lookup:
    """Итог поиска группы: одна группа, несколько, слишком много или помощь."""

    kind: str  # group | ambiguous | many | help
    group: GroupRef | None = None
    choices: tuple[GroupRef, ...] = ()

    @property
    def names(self) -> tuple[str, ...]:
        return tuple(group.name for group in self.choices)


def find_group(snapshot: Snapshot, text: str, candidates: set[str] | None = None) -> Lookup:
    """Ищет группу по сообщению, не запоминая никого и ничего.

    Сначала точное совпадение с id или с нормализованным именем, затем
    подстрока по имени/id без учёта регистра. Несколько совпадений — список
    имён, больше десяти — просьба уточнить, ничего — инструкция.
    """
    key = normalize(text)
    if not key:
        return Lookup("help")

    groups = [g for g in snapshot.groups if candidates is None or g.id in candidates]
    for group in groups:
        if group.id == key or normalize(group.name) == key:
            return Lookup("group", group=group)

    if key in _GREETINGS:
        return Lookup("help")

    if candidates is not None and is_subgroup_choice(text):
        matched = [group for group in groups if group.name.endswith(f"/{key}")]
    else:
        matched = [
            group for group in groups if key in normalize(group.name) or key in normalize(group.id)
        ]
    if not matched:
        return Lookup("help")
    if len(matched) == 1:
        return Lookup("group", group=matched[0])
    if len(matched) <= 10:
        return Lookup("ambiguous", choices=tuple(matched))
    return Lookup("many")


def reply_text(
    snapshot: Snapshot,
    lookup: Lookup,
    generated: datetime,
    now: datetime,
    *,
    view: str = "both",
    calendar: Mapping[str, str] | None = None,
    notice: str | None = None,
) -> str:
    if lookup.kind == "help":
        return HELP_TEXT
    if lookup.kind == "many":
        return MANY_TEXT
    if lookup.kind == "ambiguous":
        return AMBIGUOUS_PREFIX + "\n" + "\n".join(f"· {name}" for name in lookup.names)
    if lookup.group is None:
        return "Этой группы больше нет в расписании. Напишите название группы."
    return schedule_text(
        snapshot, lookup.group, generated, now.date(),
        view=view, calendar=calendar, notice=notice, now=now,
    )


def schedule_text(
    snapshot: Snapshot,
    group: GroupRef,
    generated: datetime,
    today: date,
    *,
    view: str = "both",
    calendar: Mapping[str, str] | None = None,
    notice: str | None = None,
    now: datetime | None = None,
) -> str:
    """Расписание группы из той же выдачи, что получают приложение и сайт."""
    days = UPCOMING_DAYS if view == "exams" else 2
    payload = schedule_payload(
        snapshot, group.id, today, days, generated,
        bells=BELLS, today=today, calendar=calendar,
    )
    if payload is not None:
        covered = {item["d"] for item in payload["days"]}
        # Явная пометка может лежать за краем выложенной колонки.
        for day in snapshot.unread.get(group.id, {}):
            if today <= day < today + timedelta(days=days) and day.isoformat() not in covered:
                payload["days"].append({"d": day.isoformat(), "l": [], "un": "missing"})
        payload["days"].sort(key=lambda item: item["d"])
    return payload_text(payload, now or datetime.combine(today, datetime.min.time()), view, notice)


def payload_text(
    payload: dict | None, now: datetime, view: str, notice: str | None,
) -> str:
    if payload is None:
        return HELP_TEXT
    today = now.date()
    teacher = payload.get("kind") == "teacher"
    blocks = [[payload["gn"]]]
    if view == "exams":
        blocks.extend(_exam_blocks(payload["days"], today, now.strftime("%H:%M"), teacher))
    else:
        days = {day["d"]: day for day in payload["days"]}
        for offset, (key, label) in enumerate((("today", "Сегодня"), ("tomorrow", "Завтра"))):
            if view not in ("both", key):
                continue
            day = today + timedelta(days=offset)
            entry = days.get(day.isoformat())
            has_schedule = entry and any(entry.get(key) for key in ("l", "st", "un"))
            if day.weekday() == 6 and not has_schedule:
                lines = ["Выходной"]
            else:
                lines = _day_lines(entry, teacher) if entry else ["Расписание ещё не опубликовано"]
            blocks.append([_heading(label, day), *lines])
    return message_text(blocks, notice)


def message_text(blocks: list[list[str]], notice: str | None = None) -> str:
    header = [[f"Важно: {notice}"]] if notice else []
    return _fit([*header, *blocks, [SOURCE_LINE]], MESSAGE_LIMIT)


def _heading(label: str, day: date) -> str:
    return f"{label}, {WEEKDAYS[day.weekday()]} {day.day}.{day.month}"


def _unread_lines(entry: dict, teacher: bool) -> list[str]:
    if entry.get("un") == "kept":
        return ["Не прочитан, показано прежнее"]
    if entry.get("un") != "missing":
        return []
    if not teacher or not entry.get("l"):
        return ["Не прочитан"]
    lines = ["День прочитан частично"]
    if kept := entry.get("uk"):
        lines.append("Прежние пары: " + ", ".join(kept))
    return lines


def _day_lines(entry: dict, teacher: bool) -> list[str]:
    """Строки одного дня: пометка непрочитанного, пары или «Пар нет»."""
    state = DAY_STATES.get(entry.get("st"))
    lines = [state] if state else []
    lines.extend(_unread_lines(entry, teacher))
    if entry.get("un") == "missing" and not teacher:
        return lines
    bells = entry.get("bl") or BELLS
    for lesson in entry.get("l", []):
        lines.append(_lesson_line(lesson, bells))
        if lesson.get("u"):
            lines.append(lesson["u"])
    if not lines:
        lines.append("Пар нет")
    return lines


def _exam_blocks(days: list[dict], today: date, minute: str, teacher: bool) -> list[list[str]]:
    blocks = [["Ближайшие экзамены"]]
    unread = None
    for entry in days:
        day = date.fromisoformat(entry["d"])
        if entry.get("un") and unread is None:
            unread = day
        if entry.get("un") == "missing" and not teacher:
            continue
        bells = entry.get("bl") or BELLS
        lessons = []
        for lesson in sorted(entry["l"], key=lambda item: item["n"]):
            if lesson.get("x"):
                continue
            if not any(EXAM_MARK.search(lesson.get(key, "")) for key in ("s", "k")):
                continue
            span = bells.get(str(lesson["n"]))
            if day == today and span and span[-1] <= minute:
                continue
            lessons.append(lesson)
        if not lessons:
            continue
        lines = [f"{WEEKDAYS[day.weekday()]}, {day:%d.%m}"]
        lines.extend(_unread_lines(entry, teacher))
        for lesson in lessons:
            lines.append(_lesson_line(lesson, bells))
            if lesson.get("u"):
                lines.append(lesson["u"])
        blocks.append(lines)
    if len(blocks) == 1:
        blocks.append(["Ближайшие экзамены не указаны."])
    if unread is not None:
        blocks.insert(1, [f"Расписание может быть неполным: {unread:%d.%m} не прочитано"])
    return blocks


def _lesson_line(lesson: dict, bells: dict[str, list[str]]) -> str:
    """«1) 09:00–10:30 Математика (Лек) · каб. 305 · Иванов И.И.»."""
    number = lesson.get("n")
    span = bells.get(str(number)) if number is not None else None
    time = "–".join(span) + " " if span else ""
    parts = [f"{number}) {time}{lesson.get('s', '')}"]
    if lesson.get("k"):
        parts[0] += f" ({lesson['k']})"
    if lesson.get("o"):
        parts.append("онлайн")
        if lesson.get("r"):
            parts.append(lesson["r"])
    elif lesson.get("r"):
        parts.append(f"каб. {lesson['r']}")
    if lesson.get("t"):
        parts.append(", ".join(lesson["t"]))
    if lesson.get("gr"):
        parts.append(lesson["gr"])
    if lesson.get("x"):
        parts.append("отменена")
    if lesson.get("c"):
        parts.append(lesson["c"])
    return " · ".join(parts)


_LESSON_RE = re.compile(r"^\d+\)\s")


def _droppable(line: str) -> bool:
    """Строка пары или ссылки: её можно обрезать, заголовки и «Пар нет» — нет."""
    return _LESSON_RE.match(line) is not None or line.startswith(("http://", "https://"))


def _fit(blocks: list[list[str]], limit: int) -> str:
    """Собирает сообщение и, если не влезает, обрезает пары с конца.

    Обрезается завтра раньше сегодняшнего (он идёт позже в списке строк),
    заголовки, «Пар нет» и пометки непрочитанного остаются.
    """
    lines: list[str] = []
    for block in blocks:
        if lines:
            lines.append("")
        lines.extend(block)

    text = "\n".join(lines)
    if len(text) <= limit:
        return text

    cut = False
    while len("\n".join(lines)) + 2 > limit:
        for i in range(len(lines) - 1, -1, -1):
            if _droppable(lines[i]):
                del lines[i]
                cut = True
                break
        else:
            break
    if cut:
        lines.insert(len(lines) - 1, "…")
    fitted = "\n".join(lines)
    return fitted if len(fitted) <= limit else fitted[:limit - 1].rstrip() + "…"
