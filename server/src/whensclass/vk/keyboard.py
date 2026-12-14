"""Клавиатуры ВК и разбор действий из отправленных сообщений."""

import datetime as dt
import json

BUTTON_ROWS = (
    (("today", "Сегодня"), ("tomorrow", "Завтра")),
    (("retakes", "Пересдачи"), ("exams", "Экзамены")),
    (("rooms", "Аудитории"),),
)
BUTTON_VIEWS = {view for row in BUTTON_ROWS for view, _ in row} | {"both"}


def _keyboard(subject: str, kind: str = "group") -> str:
    rows = BUTTON_ROWS[:1] if kind == "room" else BUTTON_ROWS
    return _keyboard_json(kind, [
        [(view, label, subject) for view, label in row] for row in rows
    ])


def _rooms_keyboard(day: dt.date, bells: dict) -> str:
    slots = [("rooms", f"{slot}-я пара", f"{day}/{slot}") for slot in bells]
    return _keyboard_json("rooms", [
        [("today", "Сегодня", "-"), ("tomorrow", "Завтра", "-")],
        *(slots[i:i + 3] for i in range(0, len(slots), 3)),
    ])


def _keyboard_json(kind: str, rows: list[list[tuple[str, str, str]]]) -> str:
    return json.dumps({
        "inline": True,
        "buttons": [[{
            "action": {
                "type": "text",
                "label": label,
                "payload": json.dumps({"view": view, kind: subject}, ensure_ascii=False),
            },
            "color": "secondary",
        } for view, label, subject in row] for row in rows],
    }, ensure_ascii=False)


def _button(payload: object) -> tuple[str, str, str] | None:
    if not isinstance(payload, str):
        return None
    try:
        data = json.loads(payload)
    except ValueError:
        return None
    if not isinstance(data, dict):
        return None
    view = data.get("view")
    if not isinstance(view, str):
        return None
    # Кнопки в прежних сообщениях ВК остаются в чате.
    if view == "next":
        view = "retakes"
    if view not in BUTTON_VIEWS and view != "teachers":
        return None
    for kind in ("group", "teacher", "room", "rooms"):
        subject = data.get(kind)
        if isinstance(subject, str) and subject and (
            kind != "room" or view in {"today", "tomorrow"}
        ):
            return kind, view, subject
    return None
