"""Лист преподавателей колледжа: неделя, строка — преподаватель, блок колонок — день.

Колледж выгружает его отдельно от листа групп, из той же системы, откуда
вставляет недели в лист групп. Поэтому он годится для сверки: пара в нём
есть — у названной группы она должна быть и у нас. Обратное не доказывает
ничего: лекцию на поток лист записывает одной, первой группой.

Раскладка (19.10.2026): строка «Преподаватель | Пара | Время | <дата> …»,
у каждого дня четыре колонки — «Дисциплина», две пустые, «Ауд.»; пара — две
строки: предмет с номером и аудиторией, под ним группа. Имя преподавателя
указано у его первой пары, таблица может начинаться со второй колонки листа.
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
    # У них «Физика (Лек)», у нас «Физика» и вид отдельно. Лист групп бывает
    # подробнее: «… ЗАЧЕТ» после предмета, которого в листе преподавателей нет.
    a, b = _norm(theirs), _norm(ours)
    base = _norm(re.sub(r"\s*\([^()]*\)\s*$", "", theirs))
    return bool(b) and (a.startswith(b) or bool(base) and b.startswith(base))


def sheet_week(title: str, today: dt.date) -> tuple[dt.date, dt.date] | None:
    """«расписание преподавателей 19.10-24.10» -> даты недели; не лист преподавателей — None.

    Имя колледж пишет руками: «26.-31.10», «26.10.-31.10», с годом, через «—».
    Берутся первая и последняя дата после слова; месяц начала не написан — как у
    конца. Год — ближайший к сегодня; неделя через Новый год кончается в следующем.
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
