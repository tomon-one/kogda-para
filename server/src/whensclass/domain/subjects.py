"""Короткие названия предметов.

В таблице колледжа названия длинные: «Основы алгоритмизации и программирования»
в виджет не влезает, а в карточке занимает две строки. Словарь даёт короткое имя
рядом с полным (`sn` в паре), а что показывать — решает человек в настройках.

Сверка без учёта регистра и ё/е; хвост «(Пр)», «(Оп)», «(СПТ)», «(Лаб)» остаётся
у короткого: «Алгоритмы (Пр)» — это практика по алгоритмам, а не другой предмет.
Незнакомый предмет короткого имени не получает: лучше полное, чем выдуманное.
"""

from __future__ import annotations

import difflib
import json
import re
from pathlib import Path

# Хвост типа занятия в скобках: его снимаем перед сверкой и возвращаем после.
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

# «Технология выполнения работ по профессии "Графический дизайнер"» — суть в
# кавычках: в виджете нужно «графический дизайнер», а не «технология…».
PROFESSION = re.compile(r"(?:по профессии|в должности)\s+[«\"“]([^»\"”]+)[»\"”]", re.IGNORECASE)

# Полное название → короткое. Каждый предмет отдельно: «Математика» и «Численные
# методы» не сводим под одно слово. Сюда добавляются предметы по мере надобности.
SHORT: dict[str, str] = json.loads(Path(__file__).with_name("short_names.json").read_text("utf-8"))


def key(name: str) -> str:
    """Ключ сверки: строчные, ё → е, лишние пробелы прочь."""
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


# В таблице колледжа опечаток много («зашиты», «прнактика», «государсва»):
# точного совпадения мало. Похожее имя ищем по близости строк, а приписки
# («… Замкна Компьютерная графика») отсекаем по началу названия.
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
    """Короткое имя без словаря — только профессия в кавычках.

    У «Технология выполнения работ по профессии "Вожатый"» суть стоит в
    кавычках, и она коротка. Обрезки первых слов не даём: у русских названий
    суть в конце, и «Основы юридической» или «Теория методика» — не имя
    предмета. Незнакомый предмет остаётся с полным.
    """
    profession = PROFESSION.search(NOTE.sub("", base).strip(" .,;:"))
    if profession is None:
        return None
    text = profession.group(1).strip()
    return text if len(text) <= 26 else None


def short_name(name: str) -> str | None:
    """Короткое имя предмета; None — только если сокращать нечего.

    Пометка «ЗАЧЕТ» — не мусор: зачётная пара отличается от обычной, и в коротком
    имени она остаётся («экономика (зачёт)»), а не пропадает.
    """
    marked = MARK.search(name) is not None
    base, suffix = split_suffix(name)
    cleaned = NOTE.sub("", base).strip(" .,;:")
    if MARK.search(cleaned):
        marked = True
        cleaned = MARK.sub("", cleaned)
    found = _find(cleaned) or abbreviate(cleaned)
    if found is None:
        # Пометку таблицы («ЗАЧЕТ») или пояснение в ячейке убрали — это уже
        # короче и чище полного: «Экономика организации» вместо «… ЗАЧЕТ».
        if cleaned and cleaned != base.strip():
            found = cleaned
        elif base != name.strip():
            found = base
    if found is None or found == name.strip():
        return None
    result = f"{found} {suffix}".strip() if suffix else found
    return f"{result} (зачёт)" if marked else result
