"""Подготовка исходного CSV с сохранением номеров строк листа."""

from __future__ import annotations

import csv
import io
from collections.abc import Callable
from datetime import date

from ..domain.models import Snapshot
from .csv_schedule import FULL_SHEET, Limits
from .groups import _HEADER_PREFIX, MIN_GROUPS
from .native import parse_group_sheet
from .teacher_sheet import TeacherPair


def read_csv(text: str) -> list[list[str]]:
    """Модуль csv учитывает кавычки и переводы строк внутри ячеек."""
    return list(csv.reader(io.StringIO(text.lstrip("﻿"))))


def collapse_export(rows: list[list[str]], min_groups: int = MIN_GROUPS) -> list[list[str]]:
    """Возвращает только строки для разбора. См. `collapse_with_rows`."""
    return collapse_with_rows(rows, min_groups)[0]


def collapse_with_rows(
    rows: list[list[str]], min_groups: int = MIN_GROUPS
) -> tuple[list[list[str]], list[int]]:
    """Возвращает строки для разбора и их исходные номера в Sheets, начиная с единицы.

    В основном заголовке «Дисциплина», «Преподаватель» и имя группы объединяются
    в одну ячейку, например «Дисциплина Преподаватель БП-1126». Повторные заголовки
    сохраняют свою структуру. Если главный заголовок уже однострочный, как в старых
    фикстурах gviz, весь лист возвращается без изменений.
    """
    for i, row in enumerate(rows):
        if sum(1 for c in row if c.strip().startswith(_HEADER_PREFIX)) >= min_groups:
            return rows, list(range(1, len(rows) + 1))
        below = rows[i + 1] if i + 1 < len(rows) else []
        if (
            sum(1 for c in row if c.strip() == "Дисциплина") >= min_groups
            and sum(1 for c in below if c.strip() == "Преподаватель") >= min_groups
        ):
            head = rows[: i + 3]
            width = max(len(r) for r in head)
            merged = [
                " ".join(
                    part
                    for part in ((r[col] if col < len(r) else "").strip() for r in head)
                    if part
                )
                for col in range(width)
            ]
            # Пустая строка между предметом и именем преподавателя нарушает связь этих строк.
            kept = [
                (n, r) for n, r in enumerate(rows[i + 3:], start=i + 4) if any(c.strip() for c in r)
            ]
            return [merged] + [r for _, r in kept], [i + 3] + [n for n, _ in kept]
    return rows, list(range(1, len(rows) + 1))


def parse_csv(
    text: str, sheet_title: str, limits: Limits = FULL_SHEET, around: date | None = None
) -> Snapshot:
    return parse_group_sheet(text, sheet_title, None, limits, around)


def parse_export(
    text: str,
    sheet_title: str,
    gid: str | None,
    limits: Limits = FULL_SHEET,
    around: date | None = None,
    previous: Snapshot | None = None,
    teacher_pairs: Callable[[date], list[TeacherPair]] | None = None,
) -> Snapshot:
    """Разобрать сырой CSV с номерами строк исходного листа."""
    return parse_group_sheet(text, sheet_title, gid, limits, around, previous, teacher_pairs)
