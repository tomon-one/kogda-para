"""Недельный лист преподавателей для сверки с расписанием групп.

Каждая пара должна быть у указанной группы. Обратная проверка ненадёжна,
поскольку для общей лекции в листе преподавателей может стоять только первая группа.

После колонок преподавателя, номера и времени пары каждому дню отведено четыре
колонки (предмет, две пустые, аудитория). Под предметом указана группа.
Имя преподавателя встречается у первой пары. Таблица может начинаться с колонки B.
"""

from __future__ import annotations

import datetime as dt
import re
from dataclasses import dataclass

_DATE = re.compile(r"(\d{2})\.(\d{2})\.(\d{4})")


@dataclass(frozen=True)
class TeacherPair:
    teacher: str
    day: dt.date
    number: int
    subject: str
    room: str
    group: str


def _norm(text: str) -> str:
    return re.sub(r"[^\w]+", "", text.lower().replace("ё", "е"))


def same_subject(theirs: str, ours: str) -> bool:
    # Лист преподавателей включает вид занятия в название («Физика (Лек)»).
    # В расписании групп вид хранится отдельно, а название может содержать «ЗАЧЕТ».
    a, b = _norm(theirs), _norm(ours)
    base = _norm(re.sub(r"\s*\([^()]*\)\s*$", "", theirs))
    return bool(b) and (a.startswith(b) or bool(base) and b.startswith(base))


def sheet_week(title: str, today: dt.date) -> tuple[dt.date, dt.date] | None:
    """Даты недели из названия вроде «расписание преподавателей 19.10-24.10» или None.

    Допустимы «26.-31.10», «26.10.-31.10» и варианты с годом или тире. Пропущенный
    месяц начала берётся из конца интервала. Год выбирается ближайший к текущей
    дате с учётом перехода через Новый год.
    """
    m = re.search(r"препод\w*(.*)", title, re.IGNORECASE)
    if not m:
        return None
    found = re.findall(r"(\d{1,2})\.(\d{1,2})?", m[1])
    if len(found) < 2 or not found[-1][1]:
        return None
    (d1, m1), (d2, m2) = found[0], found[-1]
    try:
        end_month = int(m2)
        start_month = int(m1) if m1 else end_month
        start = min(
            (dt.date(y, start_month, int(d1)) for y in (today.year - 1, today.year, today.year + 1)),
            key=lambda d: abs((d - today).days),
        )
        end = dt.date(start.year, end_month, int(d2))
        if end < start:
            end = end.replace(year=start.year + 1)
    except ValueError:
        return None
    return start, end
