"""Короткие названия предметов для карточек и виджетов.

Клиент выбирает между полным названием и `sn`. При поиске в словаре регистр
и различие е/ё не учитываются. Вид занятия сохраняется, например «Алгоритмы (Пр)».
"""

from __future__ import annotations

import difflib
import json
import re
from pathlib import Path

# Перед поиском убираем тип занятия в скобках, затем возвращаем его в название.
SUFFIX = re.compile(r"\s*\((пр|оп|спт|лаб)\)?\s*$", re.IGNORECASE)
# Пометки таблицы, которые к названию предмета не относятся: «ЗАЧЕТ», «Зачеты».
MARK = re.compile(r"\s+(зач[её]т(ы)?|зачёт)\s*$", re.IGNORECASE)
# Пояснения, которые колледж дописывает в ячейку: «преподаватель на онлайн,
# студенты в 467 кабинете», «ОМЕНА Преподаватель заболел».
NOTE = re.compile(
    r"\b(преподавател[а-я]*|студент[а-я]*|кабинет[а-я]*|онлайн|заболел[а-я]*|"
    r"омена|замена|группа|явка|обязательна)\b.*$",
    re.IGNORECASE,
)

# В названии «Технология выполнения работ по профессии "Графический дизайнер"»
# для виджета достаточно самой профессии.
PROFESSION = re.compile(r"(?:по профессии|в должности)\s+[«\"“]([^»\"”]+)[»\"”]", re.IGNORECASE)

# У разных предметов должны быть разные сокращения, даже если названия похожи.
SHORT: dict[str, str] = json.loads(Path(__file__).with_name("short_names.json").read_text("utf-8"))


def key(name: str) -> str:
    """Ключ для сравнения без регистра, различия е/ё и лишних пробелов."""
    text = name.strip().lower().replace("ё", "е")
    return re.sub(r"\s+", " ", text)


def split_suffix(name: str) -> tuple[str, str]:
    """«Информатика (Пр)» → («Информатика», «(Пр)»); «История ЗАЧЕТ» → («История», "")."""
    base = MARK.sub("", name)
    match = SUFFIX.search(base)
    if match is None:
        return base.strip(), ""
    suffix = match.group(0).strip()
    if not suffix.endswith(")"):
        suffix = ""
    return base[: match.start()].rstrip(), suffix


# Поиск по близости строк учитывает опечатки в таблице («зашиты», «прнактика»).
# Сравнение начала строки позволяет отбросить пояснение после названия.
FUZZY_CUTOFF = 0.88
MIN_FUZZY = 12


def _find(base: str) -> str | None:
    text = key(base)
    found = SHORT.get(text)
    if found is not None:
        return found
    if len(text) < MIN_FUZZY:
        return None
    # Приписка после названия: «Основы материаловедения Замкна …».
    prefixes = [name for name in SHORT if len(name) >= MIN_FUZZY and text.startswith(name)]
    if prefixes:
        return SHORT[max(prefixes, key=len)]
    close = difflib.get_close_matches(text, list(SHORT), n=1, cutoff=FUZZY_CUTOFF)
    return SHORT[close[0]] if close else None


def abbreviate(base: str) -> str | None:
    """Без словаря сокращаем только названия с профессией в кавычках.

    Первые слова вроде «Основы юридической» не позволяют определить предмет.
    """
    profession = PROFESSION.search(NOTE.sub("", base).strip(" .,;:"))
    if profession is None:
        return None
    text = profession.group(1).strip()
    return text if len(text) <= 26 else None


def short_name(name: str) -> str | None:
    """Короткое название или None, если сокращение не требуется.

    Пометка «(зачёт)» отличает зачётную пару от обычной.
    """
    marked = MARK.search(name) is not None
    base, suffix = split_suffix(name)
    cleaned = NOTE.sub("", base).strip(" .,;:")
    if MARK.search(cleaned):
        marked = True
        cleaned = MARK.sub("", cleaned)
    found = _find(cleaned) or abbreviate(cleaned)
    if found is None:
        # Даже без словарного сокращения название может стать короче за счёт пояснений.
        if cleaned and cleaned != base.strip():
            found = cleaned
        elif base != name.strip():
            found = base
    if found is None or found == name.strip():
        return None
    result = f"{found} {suffix}".strip() if suffix else found
    return f"{result} (зачёт)" if marked else result
