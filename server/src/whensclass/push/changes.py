"""Изменения расписания и напоминания для Web Push по данным ответов API.

Правила должны совпадать с Android (`ScheduleDiff.kt`, `announceChanges`
в `ScheduleRepository.kt`, `LessonAlarms.plan` и `LessonAlarms.text`).
"""

from __future__ import annotations

import datetime as dt

from ..service.bells import BELLS
from .labels import (
    _cancelled,
    _online,
    _replaces,
    day_label,
    kind_name,
    known_webinar,
    room_label,
    same_subject,
    url_host,
)

# Ограничение по числу видимых строк развёрнутого уведомления (MAX_CHANGE_LINES).
MAX_LINES = 8


def compare(old: dict | None, fresh: dict, same: bool = False) -> list[tuple[str, str]]:
    """Изменения одной группы или преподавателя по датам (`ScheduleDiff.compare`).

    `same` указывает на одну подписку даже при смене id из-за исправления имени.
    """
    if old is None or (not same and old.get("g") != fresh.get("g")):
        return []
    teacher = fresh.get("kind") == "teacher"
    name = fresh.get("gn")
    old_days = {d["d"]: d for d in old.get("days", [])}
    changes: list[tuple[str, str]] = []
    for day in fresh.get("days", []):
        before = old_days.get(day["d"])
        if before is None:
            continue
        # Потеря и восстановление данных не означают отмену и добавление занятий.
        # Если у преподавателя есть список `ug`, пропускаются только перечисленные в нём группы.
        unknown = _unknown_groups([before, day], teacher)
        if unknown is None:
            continue
        numbers = sorted({x["n"] for x in before["l"]} | {x["n"] for x in day["l"]})
        for number in numbers:
            was = [x for x in before["l"] if x["n"] == number]
            now = [x for x in day["l"] if x["n"] == number]
            if not teacher:
                _compare_number(day["d"], number, was, now, teacher, name, changes)
                continue
            # У общей пары изменение может касаться одной группы. Сравниваем группы
            # отдельно, затем объединяем одинаковые строки.
            lines: list[tuple[str, str]] = []
            was = [x for x in _per_group(was) if x.get("gr") not in unknown]
            now = [x for x in _per_group(now) if x.get("gr") not in unknown]
            _compare_number(day["d"], number, was, now, teacher, name, lines)
            changes.extend(_merge_groups(lines, {x["gr"] for x in was + now if x.get("gr")}))
    return changes


def _unknown_groups(days: list[dict], teacher: bool) -> set[str] | None:
    """Группы с неизвестным расписанием. None означает, что весь день неизвестен."""
    out: set[str] = set()
    for day in days:
        if day.get("un") != "missing":
            continue
        if not teacher or not day.get("ug"):
            return None
        out |= set(day["ug"])
    return out


def _per_group(lessons: list[dict]) -> list[dict]:
    out = []
    for lesson in lessons:
        groups = [p.strip() for p in (lesson.get("gr") or "").split(",") if p.strip()]
        out += [{**lesson, "gr": g} for g in groups] or [lesson]
    return out


# Метка для подстановки групп. В тексте пары этот знак не встречается.
_SLOT = "\x00"


def _merge_groups(lines: list[tuple[str, str]], groups: set[str]) -> list[tuple[str, str]]:
    """Объединяет совпадающие изменения разных групп, например «отменили 5 пару (А, Б)».

    Группы определяются по занятиям с этим номером, поскольку в самих именах
    могут встречаться скобки, например «ФД(1)-926».
    """
    merged: dict[tuple[str, str], list[str]] = {}
    longest_first = sorted(groups, key=len, reverse=True)
    for day, text in lines:
        found = next((g for g in longest_first if f" ({g})" in text), None)
        if found is None:
            merged.setdefault((day, text), [])
            continue
        key = (day, text.replace(f" ({found})", f" ({_SLOT})", 1))
        merged.setdefault(key, []).append(found)
    return [(day, text.replace(_SLOT, ", ".join(groups)) if groups else text)
            for (day, text), groups in merged.items()]


def _compare_number(
    day: str,
    number: int,
    was: list[dict],
    now: list[dict],
    teacher: bool,
    name: str | None,
    changes: list[tuple[str, str]],
) -> None:
    def whose(lesson: dict) -> str:
        groups = lesson.get("gr")
        if groups is None or (groups == name and not teacher):
            return ""
        return f" ({groups})"

    def own(lesson: dict) -> bool:
        return not teacher and lesson.get("gr") in (None, name)

    # Одновременные занятия подгрупп различаются по предмету, а при совпадении
    # предмета — по преподавателю.
    several = sum(map(own, was)) > 1 or sum(map(own, now)) > 1

    def named(lesson: dict) -> str:
        """Если у подгрупп один предмет, к названию добавляется преподаватель."""
        twins = several and lesson.get("t") and any(
            x["s"] == lesson["s"] and x.get("t") != lesson.get("t") for x in was + now)
        return f"{lesson['s']}, {lesson['t'][0]}" if twins else lesson["s"]

    def tag(lesson: dict) -> str:
        """Уточняет, какого занятия касается изменение без названия предмета."""
        if several and own(lesson):
            return f" ({named(lesson)})"
        return whose(lesson)

    def say(text: str) -> None:
        changes.append((day, text))

    def groups_of(lesson: dict) -> set[str]:
        value = lesson.get("gr") or (name if not teacher else None)
        return {p.strip() for p in (value or "").split(",") if p.strip()}

    def related(a: str, b: str) -> bool:
        """Разделение группы на подгруппы само по себе не меняет занятие."""
        return a == b or b.startswith(a + "/") or a.startswith(b + "/")

    def covered(group: str, among: set[str]) -> bool:
        return any(related(group, x) for x in among)

    def overlap(a: dict, b: dict) -> bool:
        return any(covered(g, groups_of(b)) for g in groups_of(a))

    def listed(lesson: dict, keep: set[str]) -> str:
        """Выбирает группы в исходном порядке."""
        value = lesson.get("gr") or ""
        return ", ".join(p.strip() for p in value.split(",") if p.strip() in keep)

    # Для общей пары добавление или удаление касается только изменившихся групп.
    before_groups = set().union(*(groups_of(x) for x in was)) if was else set()
    after_groups = set().union(*(groups_of(x) for x in now)) if now else set()

    unmatched = list(was)

    def kept_as_is(old: dict) -> bool:
        return any(_replaces(x) is None and x["s"] == old["s"] and x.get("t") == old.get("t")
                   and x.get("r") == old.get("r") for x in now)

    # Замена — одной строкой, сервер помечает её «вместо: X».
    replaced: list[dict] = []
    for lesson in now:
        instead = _replaces(lesson)
        if instead is None:
            continue
        if _cancelled(lesson) or any(x["s"] == lesson["s"] for x in was):
            continue
        # При совпадении названий заменено то занятие, у которого нет точной копии.
        index = next((i for i, x in enumerate(unmatched)
                      if x["s"] == instead and not kept_as_is(x)), -1)
        if index < 0:
            index = next((i for i, x in enumerate(unmatched) if x["s"] == instead), -1)
        if index < 0:
            index = next((i for i, x in enumerate(unmatched) if same_subject(x["s"], instead)), -1)
        if index < 0:
            continue
        old = unmatched.pop(index)
        replaced.append(lesson)
        say(f"замена {number} пары{whose(lesson)}: {named(old)} → {lesson['s']}")

    for lesson in now:
        if any(lesson is r for r in replaced):
            continue
        # При одинаковых названиях сначала сопоставляем преподавателя и кабинет.
        # Иначе удаление одной пары может выглядеть как перенос другой.
        ranked = sorted(
            (x.get("t") != lesson.get("t"), x.get("r") != lesson.get("r"), i)
            for i, x in enumerate(unmatched)
            if x["s"] == lesson["s"] and groups_of(x) == groups_of(lesson)
        )
        index = ranked[0][2] if ranked else -1
        if index < 0:
            index = next((i for i, x in enumerate(unmatched)
                          if x["s"] == lesson["s"] and overlap(x, lesson)), -1)
        if index < 0 and not teacher:
            index = next((i for i, x in enumerate(unmatched) if x["s"] == lesson["s"]), -1)
        if index < 0:
            # Исправленное название сопоставляем по преподавателю и общим группам.
            index = next((i for i, x in enumerate(unmatched)
                          if same_subject(x["s"], lesson["s"]) and overlap(x, lesson)
                          and x.get("t") == lesson.get("t")), -1)
        if index < 0:
            source = next((x for x in was if x["s"] == lesson["s"] and overlap(x, lesson)), None)
            if source is None and not teacher:
                source = next((x for x in was if x["s"] == lesson["s"]), None)
            if source is not None and not _cancelled(source) and _cancelled(lesson):
                say(f"отменили {number} пару{whose(lesson)}: {lesson['s']}")
            elif source is not None and _cancelled(source) and not _cancelled(lesson):
                say(f"вернули {number} пару{whose(lesson)}: {lesson['s']}")
            elif source is not None:
                pass
            elif _cancelled(lesson):
                say(f"отменили {number} пару{whose(lesson)}: {lesson['s']}")
            else:
                say(f"добавилась {number} пара{whose(lesson)}: {lesson['s']}")
            continue

        previous = unmatched.pop(index)
        # Подгруппу проще узнать по прежнему преподавателю.
        label = tag(previous)
        if teacher:
            added = {g for g in groups_of(lesson) if not covered(g, before_groups)}
            if added:
                say(f"добавилась {number} пара ({listed(lesson, added)}): {lesson['s']}")
            left = {g for g in groups_of(previous) if not covered(g, after_groups)}
            if left:
                say(f"убрали {number} пару ({listed(previous, left)}): {previous['s']}")
        teachers = lesson.get("t") or []
        if not _cancelled(previous) and _cancelled(lesson):
            say(f"отменили {number} пару{whose(lesson)}: {named(previous)}")
        elif _cancelled(previous) and not _cancelled(lesson):
            say(f"вернули {number} пару{whose(lesson)}: {named(previous)}")
        elif not _online(previous) and _online(lesson):
            say(f"{number} пара{label} стала онлайн")
        elif _online(previous) and not _online(lesson):
            say(f"{number} пара{label} снова очная")
        elif teachers and (previous.get("t") or []) != teachers:
            say(f"у {number} пары{label} другой преподаватель: {', '.join(teachers)}")

        room = lesson.get("r")
        if not _cancelled(lesson) and room is not None and previous.get("r") != room:
            if _online(lesson):
                say(f"у {number} пары{label} онлайн-комната {room}")
            else:
                place = room_label(room) or room
                say(f"{number} пара{label} переехала в {place}" if place.startswith("каб.")
                    else f"{number} пара{label} переехала: {place}")

        url = lesson.get("u")
        if url == previous.get("u"):
            pass
        elif url is None:
            say(f"у {number} пары{label} убрали ссылку")
        elif not known_webinar(url):
            verb = "появилась" if previous.get("u") is None else "сменилась"
            say(f"у {number} пары{label} {verb} ссылка — чужой адрес: {url_host(url)}")
        elif previous.get("u") is None:
            say(f"у {number} пары{label} появилась ссылка")
        else:
            say(f"у {number} пары{label} сменилась ссылка")

    for gone in unmatched:
        if teacher and gone.get("gr"):
            # После объединения записей занятие сохраняется у групп с тем же предметом.
            # У остальных нужно отметить удаление прежней пары.
            kept = set().union(*(groups_of(x) for x in now if same_subject(x["s"], gone["s"]))) \
                if now else set()
            left = {g for g in groups_of(gone) if not covered(g, kept)}
            if not left:
                continue
            say(f"убрали {number} пару ({listed(gone, left)}): {gone['s']}")
            continue
        # При объединении с другими группами занятие сохраняется. Если группы
        # не изменились, могла исчезнуть одна из одновременных пар.
        if any(x["s"] == gone["s"] and groups_of(x) != groups_of(gone) for x in now):
            continue
        say(f"убрали {number} пару{whose(gone)}: {named(gone)}")


def change_lines(old: dict | None, fresh: dict, today: dt.date, same: bool = False) -> list[list[str]]:
    """Строки уведомления за сегодня и завтра (`announceChanges`).

    Явная дата вроде «вт, 29 сентября» остаётся понятной после полуночи.
    """
    soon = {today.isoformat(), (today + dt.timedelta(days=1)).isoformat()}
    out: list[list[str]] = []
    for day, text in compare(old, fresh, same):
        if day in soon:
            out.append([day, f"{day_label(dt.date.fromisoformat(day))}: {text}"])
    # При ограничении длины приоритет у сегодняшних изменений.
    return out[:MAX_LINES]


def reminders(payload: dict, minutes: int, day: dt.date) -> list[dict]:
    """Время и текст напоминаний на день (`LessonAlarms.plan`).

    Для первой неотменённой пары напоминание планируется всегда. Для следующих
    оно должно приходиться на время после окончания предыдущего занятия.
    """
    today = next((d for d in payload.get("days", []) if d["d"] == day.isoformat()), None)
    if today is None or minutes <= 0:
        return []
    teacher = payload.get("kind") == "teacher"
    own = None if teacher else payload.get("gn")
    out: list[dict] = []
    busy_until: dt.datetime | None = None
    # Подгруппы могут заниматься одновременно в разных кабинетах. Для одного
    # номера пары в напоминании указываются все места.
    by_number: dict[int, list[dict]] = {}
    for lesson in today["l"]:
        by_number.setdefault(lesson["n"], []).append(lesson)
    for number in sorted(by_number):
        same = [x for x in by_number[number] if not _cancelled(x)]
        # Явная пометка отмены помогает подгруппе отличить своё занятие от чужого.
        off = [x for x in by_number[number] if _cancelled(x)]
        if not same:
            continue
        lesson = same[0]
        bells = (today.get("bl") or BELLS).get(str(number))
        if not bells:
            continue
        start = dt.datetime.combine(day, dt.time.fromisoformat(bells[0]))
        fire = start - dt.timedelta(minutes=minutes)
        during_previous = busy_until is not None and fire <= busy_until
        busy_until = dt.datetime.combine(day, dt.time.fromisoformat(bells[1]))
        if during_previous:
            continue
        names = _distinct(x["s"] for x in same)
        subject = _join_subjects(names)
        differ = len(_distinct(x["s"] for x in same + off)) > 1
        out.append({
            "at": fire,
            "start": start,
            "end": busy_until,
            "number": number,
            "title": f"{start:%H:%M} — {subject}",
            "subject": subject,
            # Кнопка «Войти» сразу открывает адрес. Разрешены только известные площадки.
            "join": next((x["u"].strip() for x in same if x.get("u") and known_webinar(x["u"].strip())), None),
            "text": reminder_text(lesson, own) if len(same) == 1 and not off
            else "\n".join([_number_line(same)] + [_pair_line(x, own, differ) for x in same]
                           + [_off_line(x, own, differ) for x in off]),
        })
    return out


def _place(lesson: dict) -> str | None:
    if _online(lesson):
        room = (lesson.get("r") or "").strip()
        return "Онлайн" + (f", комната {room}" if room else "")
    label = room_label(lesson.get("r"))
    return label[0].upper() + label[1:] if label else None


def _groups(lesson: dict, own_group: str | None) -> str | None:
    groups = (lesson.get("gr") or "").strip()
    return groups if groups and groups != own_group else None


def _sentences(parts: list[str | None]) -> str:
    text = ""
    for part in (p for p in parts if p):
        text = part if not text else text + (" " if text.endswith(".") else ". ") + part
    return text


def reminder_text(lesson: dict, own_group: str | None) -> str:
    """Место первым: напоминание читают по пути (LessonAlarms.text)."""
    kind = kind_name(lesson.get("k"))
    return _sentences([
        _place(lesson),
        f"{lesson['n']} пара" + (f", {kind.lower()}" if kind else ""),
        (lesson.get("t") or [None])[0],
        _groups(lesson, own_group),
    ])


def _join_subjects(names: list[str]) -> str:
    """Как в `joinSubjects` из DayFormat.kt, общий префикс занимает место только один раз.

    Пример заголовка — «Иностранный язык: немецкий / английский».
    """
    head = names[0].split(", ", 1)[0] if names and ", " in names[0] else ""
    if len(names) > 1 and head and all(n.startswith(head + ", ") for n in names):
        return head + ": " + " / ".join(n[len(head) + 2:] for n in names)
    return " / ".join(names)


def _distinct(subjects) -> list[str]:
    """Названия без повторов: «Физическая культура» и «Физическая культура.» — одно."""
    seen: dict[str, str] = {}
    for subject in subjects:
        seen.setdefault(subject.strip(" .").casefold(), subject.strip(" ."))
    return list(seen.values())


def _number_line(lessons: list[dict]) -> str:
    """«3 пара, практика» — тип, если он у всех пар номера один."""
    kinds = {kind_name(x.get("k")) for x in lessons}
    kind = kinds.pop() if len(kinds) == 1 else None
    return f"{lessons[0]['n']} пара" + (f", {kind.lower()}" if kind else "")


def _off_line(lesson: dict, own_group: str | None, with_subject: bool) -> str:
    """Отменённая пара того же номера: «Отменена — Немецкий. Миллер Д. Х.»."""
    head = "Отменена" + (f" — {lesson['s']}" if with_subject else "")
    return _sentences([head, (lesson.get("t") or [None])[0], _groups(lesson, own_group)])


def _pair_line(lesson: dict, own_group: str | None, with_subject: bool) -> str:
    """Строка занятия содержит место, предмет при разных названиях, преподавателя и группы.

    Номер пары указан выше, время вынесено в заголовок.
    """
    head = " — ".join(p for p in (_place(lesson), lesson["s"] if with_subject else None) if p)
    return _sentences([head, (lesson.get("t") or [None])[0], _groups(lesson, own_group)])
