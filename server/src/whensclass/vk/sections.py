"""Аудитории и пересдачи текстом для чата ВК."""

from datetime import date, datetime, timedelta

from ..api.published import _alive_since, _group_edge, published
from ..domain.models import Snapshot
from ..service.bells import BELLS, own_bells
from ..service.rooms import rooms_payload
from .render import message_text, normalize

ROOM_HELP = "Напишите «аудитория 305» или «аудитория Восход 222»."
RETAKE_PAGE_SIZE = 6


def _occupancy_incomplete(snapshot: Snapshot, shown: list[date], day: date, today: date,
                          data: dict) -> bool:
    monday = today - timedelta(days=today.weekday())
    return bool(data.get("unread")) or any(
        _alive_since(snapshot, group.id, monday)
        and (edge := _group_edge(snapshot, group.id, shown, today)) is not None
        and edge < day for group in snapshot.groups
    )


def rooms_overview(
    snapshot: Snapshot, now: datetime, day: date, slot: str, notice: str | None,
    *, next_if_missing: bool = False,
) -> tuple[str, date, dict[str, list[str]]]:
    today = now.date()
    shown = sorted(published(snapshot, today))
    if next_if_missing and day not in shown:
        day = next((value for value in shown if value > day), day)
    if day not in shown:
        return "Расписание аудиторий на этот день ещё не опубликовано.", day, {}

    bells = own_bells(snapshot, day, BELLS) or BELLS
    bells = dict(sorted(bells.items(), key=lambda item: int(item[0])))
    if slot and slot not in bells:
        return f"Этой пары нет в расписании звонков на {day:%d.%m}.", day, bells
    if not slot:
        minute = now.strftime("%H:%M")
        slot = next((n for n, span in bells.items() if day == today and span[-1] > minute),
                    next(iter(bells)))
    data = rooms_payload(snapshot, day, bells)
    busy = data.get("busy", {}).get(slot, {})
    incomplete = _occupancy_incomplete(snapshot, shown, day, today, data)
    blocks = [[f"Аудитории · {day:%d.%m} · {slot}-я пара · {'–'.join(bells[slot])}"]]
    if incomplete:
        blocks.append(["У части групп расписание неполное. Свободные аудитории не подтверждены."])
    listed = set()
    for building in data["buildings"]:
        known = [entry["room"] for entry in building["rooms"]]
        listed.update(known)
        occupied = ", ".join(room for room in known if room in busy)
        lines = [building["name"]]
        if not incomplete:
            free = ", ".join(room for room in known if room not in busy)
            lines.append(f"Свободные аудитории: {free or '—'}")
        lines.append(f"Заняты: {occupied or '—'}")
        blocks.append(lines)
    other_busy = [room for room in busy if room not in listed]
    if other_busy:
        blocks.append(["Другие занятые аудитории: " + ", ".join(other_busy)])
    if not data["buildings"] and not other_busy:
        blocks.append(["На эту пару данных об аудиториях нет."])
    return message_text(blocks, notice), day, bells


def room_text(
    snapshot: Snapshot, building: str, room: str, day: date, today: date,
    notice: str | None,
) -> str:
    blocks = [[f"Аудитория {room} · {building} · {day:%d.%m}"]]
    shown = published(snapshot, today)
    if day not in shown:
        blocks.append(["Расписание на этот день ещё не опубликовано."])
        return message_text(blocks, notice)

    bells = own_bells(snapshot, day, BELLS) or BELLS
    data = rooms_payload(snapshot, day, bells)
    if _occupancy_incomplete(snapshot, shown, day, today, data):
        blocks.append(["У части групп расписание неполное. Занятость может быть неполной."])
    lines = []
    for number, rooms in data.get("busy", {}).items():
        time = "–".join(bells.get(number, []))
        for lesson in rooms.get(room, []):
            details = [lesson["s"], lesson["g"], *lesson["t"]]
            lines.append(f"{number}) {' · '.join(filter(None, [time, *details]))}")

    known = any(
        entry["room"] == room
        for item in data["buildings"] for entry in item["rooms"]
    )
    if not lines:
        lines.append("Занятия в этой аудитории на день не указаны." if known
                     else "Аудитория в расписании не найдена.")
    blocks.append(lines)
    return message_text(blocks, notice)


def retake_text(
    payload: dict | None, today: date, notice: str | None,
    *, query: str = "", teacher_id: str | None = None, teacher_name: str = "",
) -> str:
    if payload is None:
        return "График пересдач ещё не загружен."

    day = today.isoformat()
    page_number = query.isascii() and query.isdecimal() and len(query) <= 5
    page = max(1, int(query)) if page_number else 1
    key = "" if page_number else normalize(query)
    teacher_key = normalize(teacher_name)
    blocks = [["Пересдачи"]]
    rows = []
    targets = set()
    entries = payload.get("rows", [])
    redirects = payload.get("redirects", [])
    if entries and all(row.get("slots") and all(slot["to"] < day for slot in row["slots"])
                       for row in entries):
        redirects = []
    for redirect in redirects:
        ids = redirect.get("teacher_ids") or []
        for index, name in enumerate(redirect["teachers"]):
            id_ = ids[index] if index < len(ids) else None
            name_key = normalize(name)
            selected = (id_ == teacher_id or (
                id_ is None and name_key == teacher_key
            )) if teacher_id else not key or key in name_key
            if selected:
                targets.add(normalize(redirect["to"]))
                rows.append([f"{name} · Долги принимает {redirect['to']}"])

    for row in entries:
        name = normalize(row["teacher"])
        if teacher_id:
            row_id = row.get("teacher_id")
            selected = (row_id == teacher_id or name in targets
                        or row_id is None and name == teacher_key)
        else:
            selected = not key or key in name or name in targets
        if not selected:
            continue
        slots = row.get("slots") or []
        dates = []
        for slot in slots:
            if slot["to"] < day:
                continue
            start = date.fromisoformat(slot["from"]).strftime("%d.%m")
            end = date.fromisoformat(slot["to"]).strftime("%d.%m")
            span = start if start == end else f"{start}–{end}"
            dates.append(" · ".join(filter(None, (span, slot.get("time")))))
        if slots and not dates:
            continue
        rows.append([line for line in [
            row["teacher"], *(dates if slots else [row.get("dates"), row.get("time")]),
            row.get("room"),
        ] if line])

    if not rows:
        blocks.append(["По этому запросу пересдачи не найдены." if key or teacher_id
                       else "Ближайшие пересдачи не указаны."])
    elif key or teacher_id:
        blocks.extend(rows)
    else:
        pages = (len(rows) + RETAKE_PAGE_SIZE - 1) // RETAKE_PAGE_SIZE
        page = min(page, pages)
        start = (page - 1) * RETAKE_PAGE_SIZE
        blocks.extend(rows[start:start + RETAKE_PAGE_SIZE])
        if pages > 1:
            next_page = page + 1 if page < pages else 1
            blocks.append([f"Страница {page} из {pages}. Напишите «пересдачи {next_page}» для перехода."])
    if not key and not teacher_id:
        blocks.append(["Поиск по фамилии: напишите «пересдачи Фамилия»."])
    return message_text(blocks, notice)
