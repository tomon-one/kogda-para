"""Формирование ответов API.

Короткие ключи и пропуск пустых полей уменьшают размер ответа для виджета.
Формат описан в docs/api.md.
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import UTC, date, datetime, timedelta

from ..config import settings
from ..domain.models import Lesson, SheetPlace, Snapshot, a1_column
from ..domain.subjects import short_name
from ..domain.teachers import TeacherIndex, same_person, spelling_twin
from ..service.bells import WINTER_BREAK_END, WINTER_SESSION_END, own_bells
from .published import Filling, group_published, published, teacher_published

API_VERSION = 1


def sheet_url(gid: str | None = None) -> str:
    """Ссылка на таблицу колледжа и, если известен gid, на нужный лист.

    Адрес задаёт сервер, чтобы смена таблицы не требовала обновления APK.
    Приложение добавляет к ссылке `&range=<колонка><строка>` по полям `col` и `row`.
    """
    base = f"https://docs.google.com/spreadsheets/d/{settings.spreadsheet_id}/edit"
    return f"{base}#gid={gid}" if gid else base


def _unread_mark(snapshot: Snapshot, group_id: str, day: date) -> str | None:
    """`kept` означает, что остались пары из прежнего снимка.

    Если старых пар нет, ставится `missing` даже для ранее пустого дня.
    За время между проверками колледж мог добавить занятия.
    """
    known = snapshot.unread.get(group_id, {}).get(day)
    if known is None:
        return None
    return "kept" if known and snapshot.schedule.get(group_id, {}).get(day) else "missing"


def _teacher_unread(
    snapshot: Snapshot, index: TeacherIndex, teacher_id: str, day: date
) -> tuple[str, list[str], list[str]] | None:
    """Статус дня преподавателя, затронутые группы и группы с сохранёнными парами.

    `kept` учитывает группы с его парами в этот день. Для `missing` достаточно
    занятий у группы на этой неделе или в тот же день недели в других неделях листа.
    При совпадении `missing` имеет приоритет, а `kept` передаётся отдельным списком.
    """
    names = {g.id: g.name for g in snapshot.groups}
    by_date = index.days(teacher_id)

    def groups_on(days: list[date]) -> set[str]:
        return {
            part
            for d in days
            for entry in by_date.get(d, [])
            for part in entry.group_name.split(", ")
        }

    today_groups = groups_on([day])
    monday = day - timedelta(days=day.weekday())
    week = [monday + timedelta(days=offset) for offset in range(7)]
    likely = groups_on(week + [d for d in by_date if d.weekday() == day.weekday()])
    kept, missing = [], []
    for gid in sorted(index.groups.get(teacher_id, ())):
        mark = _unread_mark(snapshot, gid, day)
        name = names.get(gid)
        if mark is None or name is None:
            continue
        if mark == "kept" and name in today_groups:
            kept.append(name)
        elif mark == "missing" and name in likely:
            missing.append(name)
    if missing:
        return "missing", missing, kept
    if kept:
        return "kept", kept, []
    return None


def _cov(dates: list[date]) -> list[str] | None:
    return [dates[0].isoformat(), dates[-1].isoformat()] if dates else None


def _place_days(
    snapshot: Snapshot, start: date, days: int
) -> tuple[str | None, dict[date, SheetPlace]]:
    """Строки дней на первом известном листе в окне.

    `range` относится к одному листу, даже если окно охватывает несколько.
    """
    places = snapshot.places
    window = [start + timedelta(days=offset) for offset in range(days)]
    gid = next((places[d].gid for d in window if d in places and places[d].gid), None)
    if gid is None:
        return None, {}
    return gid, {d: places[d] for d in window if d in places and places[d].gid == gid}


def _lesson(lesson: Lesson) -> dict:
    out: dict = {"n": lesson.number, "s": lesson.subject}
    # Клиент выбирает краткое или полное название по настройкам пользователя.
    short = short_name(lesson.subject)
    if short and short != lesson.subject:
        out["sn"] = short
    if lesson.kind:
        out["k"] = lesson.kind
    if lesson.teachers:
        out["t"] = list(lesson.teachers)
    if lesson.room:
        out["r"] = lesson.room
    if lesson.url:
        out["u"] = lesson.url
    if lesson.online:
        # У онлайн-пары ссылка может появиться позже. На очной паре по ссылке может
        # подключиться только преподаватель. Поэтому признак `o` хранится отдельно от `u`.
        out["o"] = 1
    if lesson.cancelled:
        out["x"] = 1
    if lesson.note:
        out["c"] = lesson.note
    return out


def teachers_payload(index: TeacherIndex, generated: datetime) -> dict:
    return {
        "v": API_VERSION,
        "gen": _iso(generated),
        "teachers": [
            {"id": tid, "name": name}
            for tid, name in sorted(index.names.items(), key=lambda x: x[1])
        ],
    }


def teacher_answer(
    snapshot: Snapshot,
    index: TeacherIndex,
    known_teacher,
    teacher_id: str,
    start: date,
    days: int,
    generated: datetime,
    bells: dict[str, list[str]] | None = None,
    today: date | None = None,
    marks: bool = True,
    counts: Filling | None = None,
) -> dict | None:
    """Ответ для клиента и расчёта уведомлений сайта.

    Варианты имени из `aliases` и `same_person` ведут к общему расписанию.
    Если у преподавателя из прежних снимков (`known_teacher`, 60 дней) сейчас нет пар,
    возвращаются пустые дни. Неизвестный id и неподтверждённое совпадение фамилии
    и инициалов дают None (404), чтобы клиент предложил повторный выбор.
    """
    def build(tid: str, known_name: str | None = None) -> dict | None:
        return teacher_payload(snapshot, index, tid, start, days, generated,
                               bells=bells, known_name=known_name, today=today, marks=marks, counts=counts)

    body = build(teacher_id)
    if body is None and (full := index.aliases.get(teacher_id)):
        body = build(full)
    if body is not None:
        return body
    name = known_teacher(teacher_id)
    if not name:
        return None
    if same := same_person(index, name):
        return build(same)
    if spelling_twin(index, name):
        return None
    return build(teacher_id, known_name=name)


def teacher_payload(
    snapshot: Snapshot,
    index: TeacherIndex,
    teacher_id: str,
    start: date,
    days: int,
    generated: datetime,
    bells: dict[str, list[str]] | None = None,
    known_name: str | None = None,
    today: date | None = None,
    marks: bool = True,
    counts: Filling | None = None,
) -> dict | None:
    """Расписание преподавателя или None для неизвестного id.

    `known_name` позволяет вернуть дни без пар для имени из прежних снимков.
    `marks` означает поддержку пометок непрочитанных дней (`un`, `ug`).
    """
    name = index.names.get(teacher_id) or known_name
    if name is None:
        return None

    by_date = index.days(teacher_id)
    shown = teacher_published(snapshot, index, teacher_id, today, marks, counts)
    covered = set(shown)
    gid, placed = _place_days(snapshot, start, days)

    out_days = []
    for offset in range(days):
        day = start + timedelta(days=offset)
        # За границей публикации часть групп преподавателя ещё может быть не заполнена.
        if day not in covered:
            continue
        lessons = []
        for entry in by_date.get(day, []):
            item = _lesson(entry.lesson)
            # У преподавателя на одной паре может быть несколько групп.
            item["gr"] = entry.group_name
            # Имя преподавателя уже есть в заголовке расписания.
            item.pop("t", None)
            if entry.column is not None:
                # У преподавателя каждая пара в своей колонке — колонке группы.
                item["col"] = a1_column(entry.column)
            lessons.append(item)
        out_day = {"d": day.isoformat(), "l": lessons}
        if day in placed:
            out_day["row"] = placed[day].row
        if bells and (own := own_bells(snapshot, day, bells)):
            out_day["bl"] = own
        if marks and (mark := _teacher_unread(snapshot, index, teacher_id, day)):
            out_day["un"], out_day["ug"], kept = mark
            if kept:
                out_day["uk"] = kept
        out_days.append(out_day)

    payload = {
        "v": API_VERSION,
        "g": teacher_id,
        "gn": name,
        "kind": "teacher",
        "gen": _iso(generated),
        "src": snapshot.sheet_title,
        "days": out_days,
    }
    if gid:
        payload["src_url"] = sheet_url(gid)
    if cov := _cov(shown):
        payload["cov"] = cov
    if bells:
        payload["bells"] = bells
    return payload


def groups_payload(snapshot: Snapshot, generated: datetime) -> dict:
    return {
        "v": API_VERSION,
        "gen": _iso(generated),
        "groups": [{"id": g.id, "name": g.name} for g in snapshot.groups],
    }


def schedule_payload(
    snapshot: Snapshot,
    group_id: str,
    start: date,
    days: int,
    generated: datetime,
    bells: dict[str, list[str]] | None = None,
    today: date | None = None,
    marks: bool = True,
    calendar: Mapping[str, str] | None = None,
    counts: Filling | None = None,
) -> dict | None:
    """Расписание для виджета или None для неизвестной группы.

    `today` задаёт дату колледжа для расчёта границы публикации (`group_published`).
    Без неё доступен весь лист. Состояние из `calendar` передаётся и в дни с парами.
    """
    group = next((g for g in snapshot.groups if g.id == group_id), None)
    if group is None:
        return None

    by_date = snapshot.schedule.get(group_id, {})
    shown = group_published(snapshot, group_id, today, marks, counts)
    covered = set(shown)
    gid, placed = _place_days(snapshot, start, days)

    out_days = []
    for offset in range(days):
        day = start + timedelta(days=offset)
        # Пропущенный день означает «ещё не опубликовано», пустой список — «пар нет».
        # Календарь может указывать каникулы, сессию или практику за границей расписания
        # группы. В этом случае достаточно даты в листе или в зимнем объявлении.
        state = calendar.get(day.isoformat()) if calendar is not None else None
        official_window = WINTER_SESSION_END <= day <= WINTER_BREAK_END
        if day not in covered and not (state and (day in snapshot.dates or official_window)):
            continue
        out_day = {
            "d": day.isoformat(),
            "l": [_lesson(x) for x in by_date.get(day, [])],
        }
        if day in placed:
            out_day["row"] = placed[day].row
        if (moved := snapshot.day_columns.get(group_id, {}).get(day)) is not None:
            # После повторного заголовка колонка группы может измениться. Ссылке она нужна
            # даже в пустой день. Для старых клиентов дублируем колонку в каждой паре.
            out_day["col"] = a1_column(moved)
            for item in out_day["l"]:
                item["col"] = out_day["col"]
        if state is not None:
            out_day["st"] = state
        if bells and (own := own_bells(snapshot, day, bells)):
            out_day["bl"] = own
        if marks and (mark := _unread_mark(snapshot, group_id, day)):
            out_day["un"] = mark
        out_days.append(out_day)

    payload = {
        "v": API_VERSION,
        "g": group.id,
        "gn": group.name,
        "gen": _iso(generated),
        "src": snapshot.sheet_title,
        "days": out_days,
    }
    # В ссылке на ячейку `col` и `row` должны относиться к одному листу.
    # На другом листе в этой колонке может быть другая группа.
    in_sheet = snapshot.sheet_columns.get(gid) if gid else None
    if in_sheet is None or group.id in in_sheet:
        payload["col"] = a1_column(snapshot.column_of(group, gid=gid))
    if gid:
        payload["src_url"] = sheet_url(gid)
    if cov := _cov(shown):
        payload["cov"] = cov
    if bells:
        payload["bells"] = bells
    return payload


def meta_payload(
    snapshot: Snapshot,
    generated: datetime,
    status: str,
    checked: datetime | None,
    today: date | None = None,
    failing_since: datetime | None = None,
    error: str | None = None,
    refresh: str | None = None,
    editing: bool = False,
    calendar_at: str | None = None,
) -> dict:
    """`status` учитывает непрочитанные дни для старых клиентов.

    Новые клиенты получают состояние обновления в `refresh`, а список дат в `unread`.
    На время правки таблицы `refresh` принимает значение `editing`.
    """
    # Запасная ссылка ведёт на сегодняшний или ближайший известный лист.
    # Если лист неизвестен, открывается вся книга.
    place = None
    if today is not None and snapshot.places:
        place = snapshot.places.get(today) or min(
            snapshot.places.items(), key=lambda item: abs((item[0] - today).days)
        )[1]
    out = {
        "v": API_VERSION,
        "gen": _iso(generated),
        "src": snapshot.sheet_title,
        "groups": len(snapshot.groups),
        "status": status,
        "src_url": sheet_url(place.gid if place else None),
    }
    if cov := _cov(published(snapshot, today)):
        out["cov"] = cov
    if checked:
        out["checked"] = _iso(checked)
    if calendar_at:
        # График обновляется отдельно, поэтому у его пометок своя дата проверки.
        out["calendar"] = calendar_at
    if settings.min_build > 0:
        # Клиент может предложить обновление до первого отказа с кодом 426.
        out["min"] = settings.min_build
    if status != "ok":
        # Время начала сбоя отличает краткий перерыв от длительного. Адреса удаляет refresher.
        if failing_since:
            out["since"] = _iso(failing_since)
        if error:
            out["err"] = error
    if editing:
        # Прежние версии знают только `stale` и `ok` — у них остаётся сбой.
        out["refresh"] = "editing"
    elif snapshot.unread:
        out["refresh"] = refresh or status
    if snapshot.unread:
        # В метаданных достаточно дат. Сведения о затронутых группах есть в их расписаниях.
        out["unread"] = sorted({day.isoformat() for days in snapshot.unread.values() for day in days})
    return out


def _iso(value: datetime) -> str:
    return value.astimezone(UTC).replace(microsecond=0).isoformat().replace(
        "+00:00", "Z"
    )
