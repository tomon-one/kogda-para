"""Перед обновлением эталона через python tools/update_golden.py проверьте различия в JSON.
Ответы должны оставаться совместимыми с установленными версиями приложения."""

import datetime as dt
import json
from dataclasses import replace

import pytest
from conftest import GOLDEN

from whensclass.api.payloads import groups_payload, schedule_payload
from whensclass.domain.models import GroupRef, Lesson, Snapshot
from whensclass.parser.csv_schedule import FIXTURE
from whensclass.parser.export import parse_csv

GENERATED = dt.datetime(2026, 9, 7, 3, 32, 11, tzinfo=dt.UTC)
START = dt.date(2026, 9, 7)

# Поля пары по контракту (docs/api.md). `col` — у пар дня, прочитанного по
# повторному заголовку с другой раскладкой.
LESSON_FIELDS = {"n", "s", "sn", "k", "t", "r", "u", "x", "c", "o", "col"}


@pytest.fixture(scope="module")
def snapshot(fixture_csv):
    return parse_csv(fixture_csv, "расписание групп 01.-05.09", FIXTURE)


def test_schedule_matches_golden(snapshot):
    group = next(g for g in snapshot.groups if g.name == "ИСП-924/2")
    body = schedule_payload(snapshot, group.id, START, 3, GENERATED)
    expected = json.loads((GOLDEN / "isp-924-2.json").read_text("utf-8"))
    assert body == expected


def test_unknown_group_gives_nothing(snapshot):
    assert schedule_payload(snapshot, "нет-такой", START, 3, GENERATED) is None


def test_empty_fields_are_absent(snapshot):
    group = next(g for g in snapshot.groups if g.name == "ИСП-924/2")
    body = schedule_payload(snapshot, group.id, START, 3, GENERATED)
    for day in body["days"]:
        for lesson in day["l"]:
            assert None not in lesson.values()
            assert set(lesson) <= LESSON_FIELDS


def test_moved_day_may_carry_its_column(fixture_csv):
    """При изменении порядка колонок после повторного заголовка поле `col` есть у дня и каждой пары."""
    from conftest import parse_sheet
    from test_sections import _week_from_another_template

    limits = replace(FIXTURE, settle_min_lessons=8)
    _honest, rows, _below = _week_from_another_template(fixture_csv, days=2)
    snap = parse_sheet(rows, "фикстура", limits)
    checked = 0
    for group_id, days in snap.day_columns.items():
        for day in days:
            for lesson in schedule_payload(snap, group_id, day, 1, GENERATED)["days"][0]["l"]:
                checked += 1
                assert "col" in lesson
                assert set(lesson) <= LESSON_FIELDS
    assert checked, "в перенесённых днях должны быть пары"


def test_day_out_of_coverage_is_omitted(snapshot):
    """Дата за пределами листа не попадает в ответ — это не «пар нет»."""
    group = next(g for g in snapshot.groups if g.name == "ИСП-924/2")
    body = schedule_payload(snapshot, group.id, dt.date(2026, 9, 11), 5, GENERATED)
    assert [d["d"] for d in body["days"]] == ["2026-09-11", "2026-09-12"]


def test_free_day_is_present_but_empty(snapshot):
    """А вот день без пар в ответе есть — с пустым списком."""
    group = next(g for g in snapshot.groups if g.name == "ИСП-924/2")
    body = schedule_payload(snapshot, group.id, dt.date(2026, 9, 5), 1, GENERATED)
    assert body["days"] == [{"d": "2026-09-05", "l": []}]


def test_bells_included_only_when_known(snapshot):
    group = next(g for g in snapshot.groups if g.name == "ИСП-924/2")
    assert "bells" not in schedule_payload(snapshot, group.id, START, 3, GENERATED)
    with_bells = schedule_payload(
        snapshot, group.id, START, 3, GENERATED, bells={"1": ["08:30", "10:00"]}
    )
    assert with_bells["bells"] == {"1": ["08:30", "10:00"]}


def test_groups_payload(snapshot):
    body = groups_payload(snapshot, GENERATED)
    assert body["v"] == 1
    ids = [g["id"] for g in body["groups"]]
    assert "isp-924-2" in ids
    assert len(ids) == len(set(ids)), "идентификаторы групп обязаны быть уникальны"


def test_online_without_a_link_still_says_online(snapshot):
    """Признак онлайн-занятия передаётся до появления ссылки. Разбор ячейки проверяет test_cells.py."""
    import dataclasses

    from whensclass.domain.models import Snapshot

    # В фикстуре нет онлайн-пар без ссылки. Для проверки убираем URL из существующих пар.
    group = next(g for g in snapshot.groups if g.name == "БП-926/1")
    day = dt.date(2026, 9, 11)
    bare = Snapshot(sheet_title=snapshot.sheet_title, groups=list(snapshot.groups),
                    dates=list(snapshot.dates))
    bare.schedule = {group.id: {day: [
        dataclasses.replace(x, url=None, room=None, online=True)
        for x in snapshot.schedule[group.id][day]
    ]}}
    body = schedule_payload(bare, group.id, day, 1, GENERATED)

    lessons = body["days"][0]["l"]
    assert lessons, "в фикстуре у этой группы 11 сентября четыре онлайн-пары"
    for lesson in lessons:
        assert lesson["o"] == 1
        assert "u" not in lesson, "ссылки у этих пар нет"
        assert "r" not in lesson, "вместо аудитории в ячейке стояло слово «онлайн»"


def test_offline_lesson_has_no_online_mark(snapshot):
    """У очной пары поле `o` отсутствует."""
    group = next(g for g in snapshot.groups if g.name == "ИСП-924/2")
    body = schedule_payload(snapshot, group.id, START, 3, GENERATED)

    offline = [lesson for day in body["days"] for lesson in day["l"] if "r" in lesson]
    assert offline, "в окне должны быть пары с аудиторией"
    for lesson in offline:
        assert "o" not in lesson


def _filling(filled: dict[dt.date, int], groups: int = 10) -> Snapshot:
    """Лист, где в день `d` пары вписаны у `filled[d]` групп из `groups`."""

    refs = [GroupRef(name=f"Г-{n}", id=f"g-{n}", column=2 + 4 * n) for n in range(groups)]
    snap = Snapshot(sheet_title="лист", groups=refs, dates=sorted(filled))
    for n, ref in enumerate(refs):
        snap.schedule[ref.id] = {
            day: [Lesson(number=1, subject="Математика")] for day, count in filled.items() if n < count
        }
    return snap


# Понедельник 21.09 — суббота 03.10: неделя выложена, следующая только начата.
WEEK = [dt.date(2026, 9, 21) + dt.timedelta(days=d) for d in range(6)]
NEXT = [dt.date(2026, 9, 28) + dt.timedelta(days=d) for d in range(6)]
THURSDAY = dt.date(2026, 9, 24)


def test_unfilled_next_week_is_not_published():
    """Двух заполненных групп из десяти недостаточно, чтобы считать следующую неделю опубликованной."""
    from whensclass.api.payloads import meta_payload

    snap = _filling({**{d: 10 for d in WEEK}, **{d: 2 for d in NEXT}})
    empty = schedule_payload(snap, "g-5", dt.date(2026, 9, 21), 8, GENERATED, today=THURSDAY)
    assert [d["d"] for d in empty["days"]] == [d.isoformat() for d in WEEK]
    assert empty["cov"] == ["2026-09-21", "2026-09-26"]
    meta = meta_payload(snap, GENERATED, "ok", None, today=THURSDAY)
    assert meta["cov"] == ["2026-09-21", "2026-09-26"]

    # У кого пары уже вписаны — тому неделя выложена.
    filled = schedule_payload(snap, "g-0", dt.date(2026, 9, 21), 8, GENERATED, today=THURSDAY)
    assert filled["days"][-1] == {"d": "2026-09-28", "l": [{"n": 1, "s": "Математика"}]}
    assert filled["cov"] == ["2026-09-21", "2026-10-03"]


def test_filled_week_is_published_and_holiday_inside_stays_free():
    """Внутри опубликованной недели день без занятий считается свободным."""
    filling = {**{d: 10 for d in WEEK}, **{d: 10 for d in NEXT}}
    filling[NEXT[2]] = 0
    snap = _filling(filling)
    body = schedule_payload(snap, "g-9", dt.date(2026, 9, 28), 6, GENERATED, today=THURSDAY)
    assert body["cov"] == ["2026-09-21", "2026-10-03"]
    assert {"d": "2026-09-30", "l": []} in body["days"]


def test_group_the_college_has_not_reached_sees_unpublished():
    """Группы заполняются по очереди. Срок публикации у каждой свой, даже когда большинство уже получило расписание."""
    snap = _filling({**{d: 10 for d in WEEK}, **{d: 6 for d in NEXT}})

    behind = schedule_payload(snap, "g-7", dt.date(2026, 9, 21), 13, GENERATED, today=THURSDAY)
    assert behind["cov"] == ["2026-09-21", "2026-09-26"]
    assert [d["d"] for d in behind["days"]] == [d.isoformat() for d in WEEK]

    done = schedule_payload(snap, "g-0", dt.date(2026, 9, 21), 13, GENERATED, today=THURSDAY)
    assert done["cov"] == ["2026-09-21", "2026-10-03"]


def test_unreached_group_is_cut_even_today():
    """Если колонка группы ещё не заполнена, начало новой недели не делает её понедельник свободным."""
    snap = _filling({**{d: 10 for d in WEEK}, **{d: 2 for d in NEXT}})
    monday = NEXT[0]
    body = schedule_payload(snap, "g-5", monday, 6, GENERATED, today=monday)
    assert body["cov"] == ["2026-09-21", "2026-09-26"]
    assert body["days"] == []


def test_free_days_of_a_filled_group_are_not_holes():
    """Свободный четверг между днями занятий входит в опубликованный период."""
    filling = {**{d: 10 for d in WEEK}, **{d: 2 for d in NEXT}}
    snap = _filling(filling)
    del snap.schedule["g-0"][NEXT[3]]
    body = schedule_payload(snap, "g-0", NEXT[0], 6, GENERATED, today=THURSDAY)
    assert body["cov"] == ["2026-09-21", "2026-10-03"]
    assert {"d": NEXT[3].isoformat(), "l": []} in body["days"]


def test_saturday_off_is_free_not_unpublished():
    """Даже если занятия заканчиваются в пятницу, свободная суббота входит в опубликованную неделю."""
    snap = _filling({d: 10 for d in WEEK})
    del snap.schedule["g-3"][WEEK[5]]
    body = schedule_payload(snap, "g-3", WEEK[0], 6, GENERATED, today=THURSDAY)
    assert body["cov"] == ["2026-09-21", "2026-09-26"]
    assert body["days"][-1] == {"d": "2026-09-26", "l": []}


def test_group_with_no_lessons_at_all_has_nothing_published():
    """Пустая колонка — колледж до группы не дошёл: ни `cov`, ни дней."""
    snap = _filling({d: 5 for d in WEEK})
    body = schedule_payload(snap, "g-7", WEEK[0], 6, GENERATED, today=THURSDAY)
    assert "cov" not in body
    assert body["days"] == []


def test_teacher_day_waits_for_all_his_groups():
    """Для публикации дня преподавателя нужны данные всех его групп."""
    from whensclass.api.payloads import teacher_payload
    from whensclass.domain.models import Lesson
    from whensclass.domain.teachers import build_index

    snap = _filling({**{d: 10 for d in WEEK}, **{d: 6 for d in NEXT}})
    for gid in ("g-0", "g-7"):
        for day in snap.schedule[gid]:
            snap.schedule[gid][day] = [
                Lesson(number=1 if gid == "g-0" else 2, subject="Физика", teachers=("Ковач Т.",))
            ]
    index = build_index(snap)
    tid = next(iter(index.names))
    body = teacher_payload(snap, index, tid, WEEK[0], 13, GENERATED, today=THURSDAY)
    assert body["cov"] == ["2026-09-21", "2026-09-26"]
    assert [d["d"] for d in body["days"]] == [d.isoformat() for d in WEEK]

    # Оба дописаны — неделя его.
    for day in NEXT:
        snap.schedule["g-7"][day] = [Lesson(number=2, subject="Физика", teachers=("Ковач Т.",))]
    index = build_index(snap)
    body = teacher_payload(snap, index, tid, WEEK[0], 13, GENERATED, today=THURSDAY)
    assert body["cov"] == ["2026-09-21", "2026-10-03"]


def test_group_on_practice_does_not_hide_teacher_days():
    """Пустая колонка группы на практике не ограничивает период расписания преподавателя."""
    from whensclass.api.payloads import teacher_payload
    from whensclass.domain.models import Lesson
    from whensclass.domain.teachers import build_index

    snap = _filling({**{d: 10 for d in WEEK}, **{d: 10 for d in NEXT}})
    for gid in ("g-0", "g-7"):
        for day in snap.schedule[gid]:
            snap.schedule[gid][day] = [
                Lesson(number=1 if gid == "g-0" else 2, subject="Физика", teachers=("Ковач Т.",))
            ]
    for day in NEXT:
        del snap.schedule["g-7"][day]  # g-7 на практике с 28.09
    index = build_index(snap)
    tid = next(iter(index.names))
    tuesday = NEXT[1]
    body = teacher_payload(snap, index, tid, NEXT[0], 6, GENERATED, today=tuesday)
    assert body["cov"] == ["2026-09-21", "2026-10-03"]
    today_ = next(d for d in body["days"] if d["d"] == tuesday.isoformat())
    assert [x["n"] for x in today_["l"]] == [1]


def test_group_leaving_for_practice_next_week_does_not_hide_it():
    """Если со следующей недели группа на практике, у преподавателя всё равно видно расписание других групп."""
    from whensclass.api.payloads import teacher_payload
    from whensclass.domain.models import Lesson
    from whensclass.domain.teachers import build_index

    snap = _filling({**{d: 10 for d in WEEK}, **{d: 10 for d in NEXT}})
    for gid in ("g-0", "g-7"):
        for day in snap.schedule[gid]:
            snap.schedule[gid][day] = [
                Lesson(number=1 if gid == "g-0" else 2, subject="Физика", teachers=("Ковач Т.",))
            ]
    for day in NEXT:
        del snap.schedule["g-7"][day]  # g-7 на практике с 28.09
    index = build_index(snap)
    tid = next(iter(index.names))
    body = teacher_payload(snap, index, tid, WEEK[0], 13, GENERATED, today=THURSDAY)
    assert body["cov"] == ["2026-09-21", "2026-10-03"]


def test_teacher_week_not_published_while_his_other_groups_are_not():
    """Если у одной из групп преподавателя ещё нет полного расписания, показывать свободный день преждевременно."""
    from whensclass.api.payloads import teacher_payload
    from whensclass.domain.models import Lesson
    from whensclass.domain.teachers import build_index

    snap = _filling({**{d: 10 for d in WEEK}, **{d: 10 for d in NEXT[:2]}, **{d: 1 for d in NEXT[2:]}})
    for day in snap.schedule["g-0"]:
        snap.schedule["g-0"][day] = [Lesson(number=1, subject="Физика", teachers=("Ковач Т.",))]
    for day in snap.schedule["g-7"]:
        who = "Ковач Т." if day in WEEK else "Банкрофт Л."
        snap.schedule["g-7"][day] = [Lesson(number=2, subject="Химия", teachers=(who,))]
    index = build_index(snap)
    tid = next(t for t, name in index.names.items() if name.startswith("Ковач"))
    tuesday = NEXT[1]
    body = teacher_payload(snap, index, tid, NEXT[0], 6, GENERATED, today=tuesday)
    assert body["cov"] == ["2026-09-21", tuesday.isoformat()]


def test_today_and_past_are_never_cut():
    """При частично заполненном листе период расписания группы всё равно включает сегодня."""
    snap = _filling({**{d: 10 for d in WEEK[:3]}, **{d: 1 for d in WEEK[3:]}})
    body = schedule_payload(snap, "g-5", dt.date(2026, 9, 21), 6, GENERATED, today=THURSDAY)
    assert body["cov"] == ["2026-09-21", "2026-09-24"]


def test_without_today_coverage_is_the_whole_sheet(snapshot):
    """Без `today` границы расписания определяются по всему листу."""
    group = next(g for g in snapshot.groups if g.name == "ИСП-924/2")
    body = schedule_payload(snapshot, group.id, START, 3, GENERATED)
    assert body["cov"] == [snapshot.dates[0].isoformat(), snapshot.dates[-1].isoformat()]


def test_two_unread_weeks_stay_in_cov_across_sunday():
    """Пропущенное в листе воскресенье не прерывает последовательность непрочитанных недель."""
    from whensclass.api.published import _group_edge
    from whensclass.domain.models import GroupRef, Lesson, Snapshot

    days = [dt.date(2026, 10, 5) + dt.timedelta(days=i) for i in range(20) if (dt.date(2026, 10, 5) + dt.timedelta(days=i)).weekday() != 6]
    read = [d for d in days if d <= dt.date(2026, 10, 10)]
    snap = Snapshot("лист", groups=[GroupRef("ЛД-1126", "ld-1126", 0)], dates=days,
                    schedule={"ld-1126": {d: [Lesson(number=1, subject="Право")] for d in read}},
                    unread={"ld-1126": {d: False for d in days if d > dt.date(2026, 10, 10)}})
    assert _group_edge(snap, "ld-1126", days, dt.date(2026, 10, 19)) == days[-1]
