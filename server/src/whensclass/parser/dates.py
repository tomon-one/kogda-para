"""Даты и номера строк из колонки A для ссылок на таблицу."""

from __future__ import annotations

import re
from datetime import date

from ..domain.models import SourceFormatChanged

# Ручной ввод допускает «2.09.2026 среда», «07/09/2026» и «понедельник 07.09.2026».
_DATE_RE = re.compile(r"(\d{1,2})[./](\d{1,2})[./](\d{2,4})")

_WEEKDAYS = (
    "понедельник", "вторник", "среда",
    "четверг", "пятница", "суббота", "воскресенье",
)


def _parse_date(cell: str) -> date | None:
    """Разбирает дату и сверяет её с днём недели, если он указан."""
    text = (cell or "").replace("\xa0", " ").strip()
    m = _DATE_RE.search(text)
    if not m:
        return None
    day, month, year = m.groups()
    # Название дня недели может стоять до или после даты.
    words = [w.strip(" ,.;") for w in (text[: m.start()] + " " + text[m.end():]).split()]
    weekday = next((w for w in words if w.lower() in _WEEKDAYS), None)
    number = int(year)
    if number < 100:
        # «02.09.26» тоже встречается: век дописываем сами.
        number += 2000
    try:
        value = date(number, int(month), int(day))
    except ValueError:
        # Некорректная дата вроде «32.13.2026» остаётся нераспознанной.
        return None
    if weekday is None:
        # День недели пишут не всегда: без него сверять нечем.
        return value
    expected = _WEEKDAYS[value.weekday()]
    if weekday.lower() != expected:
        # При расхождении даже одна неверная цифра может отнести пары к соседнему дню.
        raise SourceFormatChanged(
            f"дата {value:%d.%m.%Y} помечена как {weekday.lower()}, а это {expected}"
        )
    return value


def date_rows(first_column: list[str]) -> dict[date, int]:
    """Номера строк в Sheets для первой записи каждой даты.

    Для ссылок вида `range=EQ139` важна исходная нумерация до объединения
    заголовка и удаления пустых строк.
    """
    rows: dict[date, int] = {}
    for index, cell in enumerate(first_column):
        try:
            found = _parse_date(cell)
        except SourceFormatChanged:
            # Ошибку с номером строки сообщит основной разбор листа.
            continue
        if found is not None and found not in rows:
            rows[found] = index + 1
    return rows
