"""Формирование уведомлений сайта, адресов перехода и сроков доставки."""

from __future__ import annotations

import datetime as dt
import json
import zoneinfo
from urllib.parse import urlencode

from ..config import settings

# Минимальный срок доставки сводки изменений (`changes_ttl`).
CHANGES_TTL_MIN = 60
# Запас до лимита 4096 байт после шифрования (3993 байта открытого текста по RFC 8291).
MAX_PAYLOAD = 3000
MAX_LINE = 300


def changes_ttl(lines: list[list[str]], now: dt.datetime | None = None) -> int:
    """Срок доставки до конца последнего дня сводки по часам колледжа, но не меньше минуты."""
    zone = zoneinfo.ZoneInfo(settings.timezone)
    now = now or dt.datetime.now(zone)
    last = max(dt.date.fromisoformat(day) for day, _ in lines)
    end = dt.datetime.combine(last + dt.timedelta(days=1), dt.time(), tzinfo=zone)
    return max(CHANGES_TTL_MIN, int((end - now).total_seconds()))


def message(sub: dict, kind: str, title: str, body: str, data: dict | None = None,
            query: str = "") -> dict:
    """Уведомление в декларативном формате Apple.

    На iOS 18.4+ система может показать его при сбое сервис-воркера. Так подписка
    сохраняется даже при недоступности воркера. Chrome и Firefox передают тот же JSON
    сервис-воркеру. В WebKit `tag` не заменяет уведомление (WebKit 258922), поэтому
    объединение строк и закрытие прежнего уведомления выполняет сам воркер.
    """
    return {
        "web_push": 8030,
        "notification": {
            "title": title,
            "body": body,
            "navigate": site_url(sub) + query,
            "tag": kind,
            "data": {"t": kind, **(data or {})},
        },
        "mutable": True,
    }


def changes_message(sub: dict, lines: list[list[str]]) -> dict:
    """Даты нужны сервис-воркеру для объединения изменений с предыдущим уведомлением.

    При превышении MAX_PAYLOAD сначала отбрасываются последние строки с более поздними датами.
    """
    # Переносы внутри имени группы нарушили бы соответствие между строками и датами.
    kept = [[day, " ".join(text.split())[:MAX_LINE]] for day, text in lines]
    only_exams = all(text.startswith("Ссылка на экзамен · ") for _, text in kept)
    while True:
        # Сервис-воркер объединяет сообщения только для одного расписания (`who`).
        out = message(sub, "exam-link" if only_exams else "changes",
                      "Ссылка на экзамен" if only_exams else "Расписание изменилось", "\n".join(t for _, t in kept),
                      {"days": [d for d, _ in kept], "who": f"{sub['kind']}:{sub['id']}"},
                      query="#exams" if only_exams else "")
        if len(kept) == 1 or len(json.dumps(out, ensure_ascii=False).encode("utf-8")) <= MAX_PAYLOAD:
            return out
        kept = kept[:-1]


def gone_message(sub: dict) -> dict:
    """Группы или преподавателя больше нет в таблице — как в приложении."""
    if sub.get("kind") == "teacher":
        title, what = "Вас больше нет в таблице", "себя"
    else:
        title, what = "Группы больше нет в таблице", "группу"
    # Час ожидания относится только к выбору, для которого послано уведомление.
    who = f"{sub['kind']}:{sub['id']}"
    return message(sub, "gone", title,
                   f"Откройте сайт и выберите {what} заново: до этого уведомлений не будет.",
                   {"who": who}, query="?" + urlencode({"gone": 1, "who": who}))


def extras_gone_message(sub: dict, names: list[str]) -> dict:
    labels = ", ".join(name[:64] for name in names)
    if len(names) == 1:
        title = f"Группы {labels} сейчас нет в таблице"
        body = "Если группу переименовали, выберите её заново в настройках."
    else:
        title = f"Групп {labels} сейчас нет в таблице"
        body = "Если группы переименовали, выберите их заново в настройках."
    return message(sub, "extras-gone", title, body)


def site_url(sub: dict) -> str:
    return f"https://{settings.domain}/" + ("tested/" if sub.get("site") == "tested" else "")


def welcome_text(sub: dict) -> str:
    what = []
    if sub["changes"]:
        what.append("отмены и замены на сегодня и завтра")
    if sub["remind"]:
        what.append("напоминания о паре")
    if sub.get("digest"):
        what.append("сводка о завтрашнем дне")
    if what == ["сводка о завтрашнем дне"]:
        # Если включена только сводка, нужен глагол в единственном числе.
        return "Сюда будет приходить сводка о завтрашнем дне."
    return "Сюда будут приходить " + " и ".join(what) + "."
