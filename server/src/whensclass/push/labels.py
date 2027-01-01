"""Подписи и сравнение названий в уведомлениях сайта следуют правилам приложения."""

from __future__ import annotations

import datetime as dt
import re
import urllib.parse

# Дни и месяцы для «вт, 29 сентября», как formatDayDate в приложении.
WEEKDAYS = ["пн", "вт", "ср", "чт", "пт", "сб", "вс"]


MONTHS = [
    "января", "февраля", "марта", "апреля", "мая", "июня",
    "июля", "августа", "сентября", "октября", "ноября", "декабря",
]


# Площадки вебинаров колледжа (WebinarLink.kt).
WEBINAR_DOMAINS = ("mts-link.ru", "webinar.ru", "zoom.us")


INSTEAD = "вместо: "


KINDS = {
    "лек": "Лекция",
    "пр": "Практика",
    "лаб": "Лабораторная",
    "сем": "Семинар",
    "конс": "Консультация",
    "экз": "Экзамен",
    "зач": "Зачёт",
    "диф.зач": "Диф. зачёт",
    "курс.р.": "Курсовая",
}


def day_label(day: dt.date) -> str:
    return f"{WEEKDAYS[day.weekday()]}, {day.day} {MONTHS[day.month - 1]}"


def _cancelled(lesson: dict) -> bool:
    return bool(lesson.get("x"))


def _online(lesson: dict) -> bool:
    # Ссылка без признака и без аудитории — онлайн (LessonDto.isOnline).
    return bool(lesson.get("o")) or (lesson.get("u") is not None and lesson.get("r") is None)


def _replaces(lesson: dict) -> str | None:
    """Пометка «вместо: X» может стоять после причины отмены или пояснения к ссылке."""
    for part in (lesson.get("c") or "").split(";"):
        part = part.strip()
        if part.startswith(INSTEAD):
            return part[len(INSTEAD):].strip() or None
    return None


def _split(url: str) -> urllib.parse.SplitResult | None:
    """Разбирает адрес с учётом правил браузера для обратной косой черты (WHATWG URL).

    Ошибочный адрес даёт None, чтобы одна ссылка не прервала всю рассылку.
    """
    try:
        parts = urllib.parse.urlsplit(url.strip().replace("\\", "/"))
        parts.hostname, parts.port  # noqa: B018 — бросают на кривом хосте и порте
    except ValueError:
        return None
    return parts


def known_webinar(url: str) -> bool:
    # Браузер считает обратную косую черту разделителем, а java.net.URI отклоняет
    # такой адрес. Для единообразия оба клиента считают его неизвестным (format.js).
    if "\\" in url:
        return False
    parts = _split(url)
    if parts is None or parts.scheme.lower() != "https" or not parts.hostname:
        return False
    host = parts.hostname.lower().rstrip(".")
    return any(host == d or host.endswith("." + d) for d in WEBINAR_DOMAINS)


def url_host(url: str) -> str:
    """Хост, куда поведёт ссылка, — для текста «чужой адрес: …»."""
    parts = _split(url)
    return (parts.hostname if parts else None) or url


def _norm(subject: str) -> str:
    return " ".join("".join(c if c.isalnum() else " " for c in subject.casefold()).split())


def _distance(a: str, b: str) -> int:
    row = list(range(len(b) + 1))
    for i, x in enumerate(a, 1):
        prev, row[0] = row[0], i
        for j, y in enumerate(b, 1):
            prev, row[j] = row[j], min(row[j] + 1, row[j - 1] + 1, prev + (x != y))
    return row[-1]


MAX_FUZZY = 200
# Пометка зачёта после типа пары («… (Пр) ЗАЧЕТ») остаётся в названии, а пара та же.
_MARK = re.compile(r" (зачет|зачёт|зачеты|экзамен)$")


def same_subject(a: str, b: str) -> bool:
    """Сравнивает названия по правилам ScheduleDiff.sameSubject.

    Правка регистра, пунктуации или опечатки, уточнение «А / Б» вместо «А» и пометка
    «ЗАЧЕТ» не должны создавать ложные уведомления об удалении и добавлении пары.
    """
    if a == b:
        return True
    na, nb = _norm(a), _norm(b)
    if na == nb or _MARK.sub("", na) == _MARK.sub("", nb):
        return True
    head_a, head_b = _norm(a.split("/")[0]), _norm(b.split("/")[0])
    if head_a and head_a == head_b:
        return True
    # Расстояние редактирования имеет квадратичную сложность. Для слишком длинных
    # названий поиск опечаток может задержать всю рассылку.
    if max(len(na), len(nb)) > MAX_FUZZY or abs(len(na) - len(nb)) > 2:
        return False
    return min(len(na), len(nb)) >= 8 and _distance(na, nb) <= 2


def room_label(room: str | None) -> str | None:
    """«каб. 275» для номера, словесное место — как есть (roomLabel)."""
    text = (room or "").strip()
    if not text:
        return None
    looks_like_number = len(text) <= 8 and all(c.isdigit() or c in "/-.абвгАБВГ" for c in text)
    return f"каб. {text}" if looks_like_number else text


def kind_name(kind: str | None) -> str | None:
    key = (kind or "").strip().lower()
    if not key:
        return None
    return KINDS.get(key, kind)
