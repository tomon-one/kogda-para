"""Расписание преподавателей строится из того же снимка, что и расписание групп.

Имена берутся из ячеек с занятиями. Отдельные листы преподавателей служат для сверки.
"""

from __future__ import annotations

import datetime as dt
import logging
import re
from dataclasses import dataclass, field

from .ids import group_id
from .models import Lesson, Snapshot

log = logging.getLogger(__name__)

# Имя-отчество без фамилии («Анастасия Дмитриевна») и сокращение («СПТ»).
PATRONYMIC_RE = re.compile(r"^[А-ЯЁ][а-яё]+\s+[А-ЯЁ][а-яё]+(?:вич|вна|ична|инична|ич)$")
ABBREVIATION_RE = re.compile(r"^[А-ЯЁA-Z]{2,6}$")


@dataclass
class TeacherLesson:
    """Пара в расписании преподавателя: та же, но с указанием группы."""

    lesson: Lesson
    group_name: str
    # Для ссылки на общую пару нескольких групп берётся колонка первой группы.
    column: int | None = None


@dataclass
class TeacherIndex:
    """Кто когда преподаёт. Собирается один раз на снимок."""

    # id преподавателя -> его имя как в таблице
    names: dict[str, str] = field(default_factory=dict)
    # id -> дата -> пары
    schedule: dict[str, dict[dt.date, list[TeacherLesson]]] = field(default_factory=dict)
    # id преподавателя → группы с его занятиями для расчёта границы публикации.
    groups: dict[str, set[str]] = field(default_factory=dict)
    # id краткой записи → id полного имени. Прежние ссылки продолжают работать.
    aliases: dict[str, str] = field(default_factory=dict)

    def days(self, teacher: str) -> dict[dt.date, list[TeacherLesson]]:
        return self.schedule.get(teacher, {})


def teacher_id(name: str) -> str:
    """Слаг преподавателя. Правила те же, что у групп."""
    return group_id(name)


def not_a_person(name: str) -> bool:
    """Имя без фамилии или «СПТ» остаётся в ячейке, но не даёт устойчивого id для выбора."""
    return bool(PATRONYMIC_RE.match(name) or ABBREVIATION_RE.match(name))


def _surname_initials(name: str) -> tuple[str, str]:
    """«Нечаев Сергей Алексеевич», «Филатова Л.А.» -> (фамилия, инициалы)."""
    words = [w for w in re.split(r"[\s.]+", name.replace("ё", "е").replace("Ё", "Е")) if w]
    if not words:
        return "", ""
    return words[0].casefold(), "".join(w[0].casefold() for w in words[1:])


def spelling_twin(index: TeacherIndex | None, name: str) -> str | None:
    """Ищет другое написание с той же фамилией и инициалами среди преподавателей с парами."""
    if index is None:
        return None
    surname, initials = _surname_initials(name)
    if not surname or not initials:
        return None
    for tid, other in index.names.items():
        same = other != name and _surname_initials(other) == (surname, initials)
        if same and index.schedule.get(tid):
            return tid
    return None


def same_person(index: TeacherIndex | None, name: str) -> str | None:
    """Возвращает действующий id после исправления имени в таблице.

    Как в `_full_names`, при совпадении фамилии и инициалов допустима разница
    в одну букву. Для краткого имени требуется единственное полное совпадение.
    """
    if index is None:
        return None
    key = _surname_initials(name)
    if not key[0] or not key[1]:
        return None
    candidates = [
        tid for tid, other in index.names.items()
        if other != name and _surname_initials(other) == key and index.schedule.get(tid)
    ]
    if _short(name):
        full = [tid for tid in candidates if not _short(index.names[tid])]
        return full[0] if len(full) == 1 else None
    return next((tid for tid in candidates if _one_letter_apart(index.names[tid], name)), None)


def _short(name: str) -> bool:
    """«Филатова Л.А.», «Сеченов Д. С.» — фамилия и одни инициалы."""
    words = [w for w in re.split(r"[\s.]+", name) if w]
    return len(words) >= 2 and all(len(w) == 1 for w in words[1:])


def _one_letter_apart(a: str, b: str) -> bool:
    """Одна вставка, удаление или замена буквы: «Данил» и «Даниил»,
    «Паловна» и «Павловна». «Анна» и «Алла» — две буквы, разные люди."""
    a, b = (x.casefold().replace("ё", "е") for x in (a, b))
    if len(a) > len(b):
        a, b = b, a
    if len(b) - len(a) > 1:
        return False
    i = 0
    while i < len(a) and a[i] == b[i]:
        i += 1
    if len(a) == len(b):
        return a[i + 1:] == b[i + 1:]
    return a[i:] == b[i + 1:]


def _full_names(snapshot: Snapshot) -> dict[str, str]:
    """Объединяет варианты одного имени в листе, чтобы пары не делились между разными id.

    Если фамилия и инициалы совпадают, а полные имена различаются на одну букву,
    выбирается более частое написание. Краткое имя должно соответствовать только
    одному полному имени с той же фамилией и инициалами.
    """
    count: dict[str, int] = {}
    for by_date in snapshot.schedule.values():
        for lessons in by_date.values():
            for lesson in lessons:
                for name in lesson.teachers:
                    if name.strip():
                        count[name.strip()] = count.get(name.strip(), 0) + 1
    full: dict[tuple[str, str], list[str]] = {}
    for name in sorted(count, key=lambda n: (-count[n], n)):
        if not _short(name):
            full.setdefault(_surname_initials(name), []).append(name)
    out = {}
    people: dict[tuple[str, str], list[str]] = {}
    for key, names in full.items():
        for name in names:
            main = next((p for p in people.get(key, []) if _one_letter_apart(p, name)), None)
            if main is None:
                people.setdefault(key, []).append(name)
            else:
                out[name] = main
    for name in count:
        if _short(name):
            candidates = people.get(_surname_initials(name), [])
            if len(candidates) == 1:
                out[name] = candidates[0]
    return out


# «С-926/1»: подгруппа группы «С-926» (как SUBGROUP_RE разбора).
_SUBGROUP = re.compile(r"(.+?)\s*/\s*\d+")


def build_index(snapshot: Snapshot) -> TeacherIndex:
    """Собирает расписание преподавателей по занятиям групп.

    Общая пара нескольких групп даёт одну запись. Названия одного предмета могут
    различаться, поэтому из них выбирается самое длинное. У объединяемых пар должны
    совпасть день, номер, аудитория, ссылка и признаки онлайна и отмены. Иначе
    отмена для одной группы могла бы распространиться на остальные.
    """
    index = TeacherIndex()
    # (id, дата, номер пары, состояние) -> список групп
    Key = tuple[str, dt.date, int, tuple]
    merged: dict[Key, list[str]] = {}
    best: dict[Key, Lesson] = {}
    columns: dict[Key, int] = {}

    by_id = {g.id: g for g in snapshot.groups}
    full_names = _full_names(snapshot)
    for gid, by_date in snapshot.schedule.items():
        group = by_id.get(gid)
        if group is None:
            continue
        for day, lessons in by_date.items():
            for lesson in lessons:
                for teacher in lesson.teachers:
                    name = teacher.strip()
                    if not name or not_a_person(name):
                        continue
                    if name in full_names:
                        try:
                            index.aliases[teacher_id(name)] = teacher_id(full_names[name])
                        except ValueError:
                            pass
                        name = full_names[name]
                    try:
                        tid = teacher_id(name)
                    except ValueError:
                        # Ошибка в одном имени не должна прерывать построение всего индекса.
                        log.warning("у преподавателя %r нет идентификатора — пропускаю", name)
                        continue
                    index.names.setdefault(tid, name)
                    index.groups.setdefault(tid, set()).add(gid)
                    state = (
                        lesson.room, lesson.url, lesson.online,
                        lesson.cancelled,
                    )
                    key = (tid, day, lesson.number, state)
                    merged.setdefault(key, []).append(group.name)
                    columns.setdefault(key, snapshot.column_of(group, day))
                    known = best.get(key)
                    if known is None or len(lesson.subject) > len(known.subject):
                        best[key] = lesson

    for key, groups in merged.items():
        tid, day, _number, _state = key
        names = set(groups)
        # Если указана вся группа, перечислять её подгруппы повторно не нужно.
        names = {n for n in names if not ((m := _SUBGROUP.fullmatch(n)) and m[1] in names)}
        entry = TeacherLesson(
            lesson=best[key],
            group_name=", ".join(sorted(names)),
            column=columns.get(key),
        )
        index.schedule.setdefault(tid, {}).setdefault(day, []).append(entry)

    for by_date in index.schedule.values():
        for day_lessons in by_date.values():
            day_lessons.sort(key=lambda x: x.lesson.number)
    return index
