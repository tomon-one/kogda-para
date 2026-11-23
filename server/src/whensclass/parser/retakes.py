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

import csv
import datetime as dt
import io
import re
from dataclasses import dataclass, field

from ..domain.models import SourceFormatChanged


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


_HEADS = {
    "teacher": re.compile(r"фио|преподавател", re.IGNORECASE),
    "dates": re.compile(r"дата", re.IGNORECASE),
    "time": re.compile(r"время", re.IGNORECASE),
    "room": re.compile(r"кабинет|ауд", re.IGNORECASE),
}
_REDIRECTS = re.compile(r"обращаться", re.IGNORECASE)
_TITLE = re.compile(r"пересдач|задолженност", re.IGNORECASE)
_MONTHS = ("январ", "феврал", "март", "апрел", "ма", "июн", "июл", "август", "сентябр", "октябр", "ноябр", "декабр")


def _title_months(title: str) -> list[tuple[int, int]]:
    """Год и месяц каждого месяца заголовка по порядку: «декабрь 2026 – январь
    2027» -> [(2026, 12), (2027, 1)]. Месяцу — год, идущий за ним в тексте
    (иначе последний перед ним); «декабрь – январь 2027»: декабрь — 2026-й.
    Год стоит у первого месяца или в заголовке учебный год («декабрь 2026 –
    январь», «декабрь-январь 2026-2027»): январь — следующий."""
    years = [(m.start(), int(m[1])) for m in re.finditer(r"\b(20\d{2})\b", title)]
    if not years:
        return []
    found = []
    for word in re.finditer(r"[а-яё]+", title.lower()):
        w = word[0]
        month = next(
            (i + 1 for i, stem in enumerate(_MONTHS) if w.startswith(stem) and (stem != "ма" or w in ("май", "мая"))),
            None,
        )
        if month:
            after = [y for at, y in years if at > word.start()]
            found.append([after[0] if after else years[-1][1], month, word.start()])
    for i in range(len(found) - 2, -1, -1):
        year, month, start = found[i]
        if year != found[i + 1][0] or month <= found[i + 1][1]:
            continue
        school_year = re.search(rf"\b{year}\s*[-–—/]\s*(?:20)?{(year + 1) % 100:02d}\b", title)
        if school_year or any(start < at < found[i + 1][2] for at, _ in years):
            found[i + 1][0] += 1
        else:
            found[i][0] -= 1
    return [(y, m) for y, m, _ in found]


def _title_month(title: str) -> tuple[int, int] | None:
    """Последний месяц заголовка с годом («График пересдач, октябрь 2026 г.»)."""
    months = _title_months(title)
    return max(months) if months else None


def _anchor(title: str, today: dt.date) -> dt.date:
    """От какого дня считать год дат без года: месяц и год из заголовка листа
    («График пересдач, октябрь 2026 г.»), если они там есть, иначе сегодня.
    Иначе лист, пролежавший полгода, «переехал» бы в следующий год."""
    year = re.search(r"\b(20\d{2})\b", title)
    if not year:
        return today
    if months := _title_months(title):
        return dt.date(*min(months), 15)
    # Учебный год без месяца («2026-2027 уч. год», «2026/27»): сентябрь —
    # первого года, январь — второго; середина — новый год между ними.
    span = re.search(r"\b(20\d{2})\s*[-–/]\s*(?:20)?(\d{2})\b", title)
    if span and (int(span[1]) + 1) % 100 == int(span[2]):
        return dt.date(int(span[1]) + 1, 1, 1)
    return dt.date(int(year[1]), 7, 1)


def _clean(cell: str) -> str:
    return " ".join((cell or "").split())


def _names(cell: str) -> list[str]:
    """«Лапенко Н.А., Оленйник, Пьянкова,Фомин» -> четыре имени."""
    return [part for part in (_clean(p) for p in cell.split(",")) if part]


# Год у даты бывает («22.10.2026»): тогда он и берётся, а не ближайший.
_YEAR = r"(?:\.(\d{4}|\d{2}))?"
_RANGE = re.compile(r"(\d{1,2})\.?\s*[-–]\s*(\d{1,2})\.(\d{1,2})" + _YEAR + r"\.?")
_DAY = re.compile(r"(\d{1,2})\.(\d{1,2})" + _YEAR + r"\.?")
_CLOCK = re.compile(r"(\d{1,2})[.:](\d{2})\s*[-–]\s*(\d{1,2})[.:](\d{2})")
_ONE_CLOCK = re.compile(r"(\d{1,2})[.:](\d{2})")


def _clock(text: str) -> str:
    """«16.00-17.30» -> «16:00–17:30», «17.40» -> «17:40»; не время — как есть."""
    if m := _CLOCK.fullmatch(text.strip()):
        return f"{int(m[1])}:{m[2]}–{int(m[3])}:{m[4]}"
    if m := _ONE_CLOCK.fullmatch(text.strip()):
        return f"{int(m[1])}:{m[2]}"
    return text.strip()


def _day(day: int, month: int, today: dt.date, year: str | None = None) -> dt.date | None:
    """День без года — ближайший к сегодня: в декабре «14.01» — январь
    следующего года, в январе «22.12» — прошлого. С годом — он."""
    if year:
        try:
            return dt.date(int(year) if len(year) == 4 else 2000 + int(year), month, day)
        except ValueError:
            return None
    found = []
    for near in (today.year - 1, today.year, today.year + 1):
        try:
            found.append(dt.date(near, month, day))
        except ValueError:
            pass
    return min(found, key=lambda d: abs((d - today).days), default=None)


MAX_SLOTS = 40


def parse_slots(dates: str, time: str, today: dt.date) -> list[Slot]:
    """«14.10; 16.10» и «10.00-14.30; 9.30-17.30» -> два дня, каждый со своим временем.

    Дат через «;» столько же, сколько времён, — идут парами; время одно — у
    всех дат; иначе у каждой даты все времена. Хоть одна дата не разобралась —
    пусто: половина разобранного хуже текста как есть.
    """
    parts = [p.strip() for p in dates.split(";") if p.strip()]
    times = [_clock(t) for t in time.split(";") if t.strip()]
    # Живой лист даёт до двух дат и двух времён. Сотни через «;» — не
    # пересдачи, а мусор, и склейка «каждой дате все времена» растёт как их
    # произведение: такую ячейку оставляем текстом.
    if len(parts) > MAX_SLOTS or len(times) > MAX_SLOTS:
        return []
    spans: list[tuple[dt.date, dt.date]] = []
    for part in parts:
        if m := _RANGE.fullmatch(part):
            start = _day(int(m[1]), int(m[3]), today, m[4])
            try:
                end = start.replace(day=int(m[2])) if start else None
            except ValueError:
                end = None
        elif m := _DAY.fullmatch(part):
            start = end = _day(int(m[1]), int(m[2]), today, m[3])
        else:
            return []
        if start is None or end is None or end < start:
            return []
        spans.append((start, end))
    if len(times) == len(spans):
        paired = times
    else:
        paired = [", ".join(times)] * len(spans)
    return [Slot(start, end, t) for (start, end), t in zip(spans, paired)]


def parse_retakes(text: str, today: dt.date | None = None) -> Retakes:
    rows = list(csv.reader(io.StringIO(text.lstrip("﻿"))))
    today = today or dt.date.today()
    for i, row in enumerate(rows):
        if any(_clean(c).casefold().startswith("наименование комиссии") for c in row):
            title_row = next(
                (j for j in range(i - 1, -1, -1) if any("комиссионные пересдачи" in _clean(c).casefold() for c in rows[j])),
                i,
            )
            title = next((_clean(c) for c in rows[title_row] if _TITLE.search(c)), "Комиссионные пересдачи")
            commissions = _parse_commissions(rows[i:], title, today)
            preceding = [[_clean(c) for c in r] for r in rows[:title_row]]
            try:
                teachers = _parse_teachers(preceding, today)
            except SourceFormatChanged:
                return commissions
            if not teachers.rows or (teachers.last is not None and teachers.last < today):
                return commissions
            if not commissions.rows or (commissions.last is not None and commissions.last < today):
                return teachers
            return Retakes(
                "Пересдачи", teachers.rows + commissions.rows, teachers.redirects,
                max(teachers.last, commissions.last) if teachers.last and commissions.last else None,
            )
    return _parse_teachers([[_clean(c) for c in row] for row in rows], today)


def _session_values(value: str, dates: list[str], unknown: str = "") -> list[str]:
    lines = [_clean(line) for line in value.split("\n")]
    # Лишние пустые строки в конце ячейки не несут данных. Пустые между
    # датами и кабинетами важны: без них кабинет попадёт не к тому дню.
    if len(lines) >= len(dates) and not any(lines[len(dates):]):
        return lines[:len(dates)]
    if len(lines) == 1:
        return lines * len(dates)
    return [unknown] * len(dates)


def _parse_commissions(rows: list[list[str]], title: str, today: dt.date) -> Retakes:
    head = [_clean(c).casefold() for c in rows[0]]
    try:
        number = head.index("№ п/п")
        members = next(i for i, c in enumerate(head) if c.startswith("наименование комиссии"))
        date = head.index("дата заседания")
        time = head.index("время заседания")
        room = head.index("кабинет")
        address = head.index("адрес")
    except (ValueError, StopIteration) as exc:
        raise SourceFormatChanged("лист пересдач: не прочитан заголовок графика комиссий") from exc

    section = ""
    retakes: list[Retake] = []
    for row in rows[1:]:
        if len(row) <= number:
            continue
        entry = _clean(row[number])
        if entry and not entry.isdecimal():
            section = entry
            continue
        if not entry or len(row) <= max(members, date) or not row[date].strip():
            continue
        # Последние адреса могут стоять слева в объединённой ячейке.
        location = _clean(row[address]) if address < len(row) else ""
        if not location and address > room + 1:
            location = _clean(row[address - 1]) if address - 1 < len(row) else ""
        staff = ", ".join(line.strip(" ,") for line in row[members].splitlines() if line.strip(" ,"))
        name = f"{section} — {staff}" if section and staff else section or staff
        dates = [_clean(line) for line in row[date].split("\n")]
        times = _session_values(row[time] if time < len(row) else "", dates, "Время уточните в таблице колледжа")
        rooms = _session_values(row[room] if room < len(row) else "", dates)
        by_location: dict[str, list[tuple[str, str]]] = {}
        for day, when, cabinet in zip(dates, times, rooms):
            if day:
                place = f"{cabinet or '—'} · {location}" if location else cabinet
                by_location.setdefault(place, []).append((day, when))
        for place, sessions in by_location.items():
            date_text = "; ".join(day for day, _ in sessions)
            time_text = "; ".join(when for _, when in sessions)
            slots = [slot for day, when in sessions for slot in parse_slots(day, when, today)]
            retakes.append(Retake(
                name, date_text, time_text, place,
                slots if len(slots) == len(sessions) else [], commission=True,
            ))
    return Retakes(title, retakes, [], _last_day(title, retakes, today))


def _parse_teachers(rows: list[list[str]], today: dt.date) -> Retakes:

    head = None
    for i, row in enumerate(rows):
        cols = {}
        for key, pattern in _HEADS.items():
            col = next((c for c, v in enumerate(row) if v and pattern.search(v)), None)
            if col is not None:
                cols[key] = col
        if len(cols) == len(_HEADS):
            head = i, cols
            break
    if head is None:
        raise SourceFormatChanged("лист пересдач: не нашёл заголовка «ФИО преподавателя / Дата / Время / Кабинет»")
    start, cols = head

    def cell(row: list[str], key: str) -> str:
        col = cols[key]
        return row[col] if col < len(row) else ""

    title = next(
        (v for row in rows[:start] for v in row if v and _TITLE.search(v)),
        "Пересдачи",
    )

    anchor = _anchor(title, today)
    retakes: list[Retake] = []
    i = start + 1
    while i < len(rows):
        row = rows[i]
        teacher = cell(row, "teacher")
        # Вторая таблица начинается строкой «Обращаться к …» без преподавателя;
        # то же слово в датах или кабинете строки с преподавателем — её текст.
        if not teacher and any(_REDIRECTS.search(v) for v in row if v):
            break
        if teacher:
            dates, time = cell(row, "dates"), cell(row, "time")
            retakes.append(Retake(
                teacher.rstrip(","), dates, time, cell(row, "room"),
                parse_slots(dates, time, anchor),
            ))
        i += 1
    # Заголовок есть, а строк нет — таблицу очистили: пересдач нет, это не сбой.

    # Вторая таблица: номер, кому обращаться (колонка ФИО), чьи долги — в
    # колонке дат, по строке на имя или через запятую в одной.
    redirects: list[Redirect] = []
    for row in rows[i + 1:]:
        to, whose = cell(row, "teacher"), cell(row, "dates")
        if to:
            redirects.append(Redirect(to))
        if whose and redirects:
            redirects[-1].teachers.extend(_names(whose))
    redirects = [r for r in redirects if r.teachers]
    return Retakes(title, retakes, redirects, _last_day(title, retakes, anchor))


_ANY_DAY = re.compile(r"(?<![\d.])(\d{1,2})\.(\d{1,2})" + _YEAR)


def _last_day(title: str, rows: list[Retake], anchor: dt.date) -> dt.date | None:
    """Последний день листа — самая поздняя дата его строк.

    Строка, чьи даты не разобрались («19.10; 21.10 перенос на 26.10»), идёт
    до самой поздней даты в её тексте; без единой даты («по договорённости») —
    до конца месяца из заголовка, а без месяца в заголовке конец листа неизвестен.
    """
    month = _title_month(title)
    month_end = None
    if month:
        first_next = dt.date(month[0] + month[1] // 12, month[1] % 12 + 1, 1)
        month_end = first_next - dt.timedelta(days=1)
    last = None
    for row in rows:
        if row.slots:
            end = max(s.end for s in row.slots)
        else:
            days = [_day(int(m[1]), int(m[2]), anchor, m[3]) for m in _ANY_DAY.finditer(row.dates)]
            days = [d for d in days if d]
            end = max(days) if days else month_end
        if end is None:
            return None
        last = end if last is None else max(last, end)
    return last
