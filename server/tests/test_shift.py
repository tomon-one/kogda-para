"""Детектор сдвига: обе стороны порогов — абсолютными числами.

Пороги — числами, а не от констант детектора; атаки — в обе стороны, а не
только «сосед справа»; честная сторона — на паре живых версий листа
18.09.2026 (17:00 и 21:20, в 21:20 впервые пришла неделя 21–26.09).
"""

import copy
import csv
import dataclasses
import datetime as dt
import gzip
import io

import pytest
from conftest import FIXTURES, parse_sheet
from test_invariants import synthetic_sheet
from test_refresh_failures import TODAY

from whensclass.domain.models import Lesson, SourceFormatChanged
from whensclass.parser.csv_schedule import FIXTURE
from whensclass.parser.export import collapse_export, parse_export, read_csv
from whensclass.parser.shift import check_shift, shift_seed
from whensclass.parser.teacher_sheet import TeacherPair
from whensclass.service import refresher as refresher_mod
from whensclass.service.refresher import Refresher
from whensclass.storage.snapshot_store import SnapshotStore

# Строки листа с неделей 21–26.09 в версии 18.09 21:20 (как в Sheets).
NEW_WEEK = (214, 285)
BLOCKS = list(range(2, 683, 4))


def shifted(honest, window, k, since=7):
    """Группы `window` (индексы по колонкам) с дня `since` получают пары группы через k."""
    out = copy.deepcopy(honest)
    ids = [g.id for g in honest.groups]
    for i in window:
        for day in honest.dates[since:]:
            out.schedule[ids[i]][day] = list(honest.schedule[ids[i + k]][day])
    return out


@pytest.mark.parametrize("k", [1, -1, 3, -4])
def test_history_rejects_six_groups_and_passes_five(k):
    """Голоса по истории: 5 групп подряд — честный разброс, 6 — сдвиг."""
    honest = synthetic_sheet()
    check_shift(shifted(honest, range(8, 13), k))
    side = "правее" if k > 0 else "левее"
    with pytest.raises(SourceFormatChanged, match=f"на {abs(k)} колонк\\w+ {side}"):
        check_shift(shifted(honest, range(8, 14), k))


def test_left_neighbour_is_the_block_insertion():
    """Вставка блока — самая частая правка колледжа — даёт группе пары соседа
    слева."""
    honest = synthetic_sheet()
    ids = [g.id for g in honest.groups]
    tail = shifted(honest, range(10, len(ids)), -1)
    with pytest.raises(SourceFormatChanged, match="левее"):
        check_shift(tail)


def test_previous_version_rejects_three_groups_and_passes_two():
    """Правка уже выложенной недели сверяется с прежней версией: окно в три
    группы — сдвиг, в две — ещё нет (честный максимум по архиву — одна)."""
    honest = synthetic_sheet()
    check_shift(shifted(honest, range(8, 10), 1), previous=honest)
    with pytest.raises(SourceFormatChanged, match="против прежней версии"):
        check_shift(shifted(honest, range(8, 11), 1), previous=honest)
    with pytest.raises(SourceFormatChanged, match="против прежней версии"):
        check_shift(shifted(honest, range(8, 11), -2), previous=honest)


def test_shared_lectures_of_subgroups_are_not_votes():
    """Подгруппы с общими парами: у соседа то же, что у своей — не голос ни
    по истории, ни против прежней версии."""
    honest = synthetic_sheet()
    for i in range(0, len(honest.groups) - 1, 2):
        a, b = honest.groups[i].id, honest.groups[i + 1].id
        for day in honest.dates:
            honest.schedule[b][day] = list(honest.schedule[a][day])
    check_shift(honest, previous=honest)


def _vertical(honest, gid, days, step=1):
    out = copy.deepcopy(honest)
    for day in days:
        out.schedule[gid][day] = [
            dataclasses.replace(x, number=x.number - step)
            for x in honest.schedule[gid][day]
            if x.number - step >= 1
        ]
    return out


def test_vertical_shift_on_three_days():
    """«удалить ячейки, сдвиг вверх» в блоке
    группы — её пары съезжают на номер до конца листа. Один-два дня —
    законная перестановка, три — сдвиг. У одной группы это подозрение, а не
    отказ: 25.09 колледж так переставил неделю КП-923 и держал её трое суток.
    У двух групп — отказ."""
    honest = synthetic_sheet()
    gid, other = honest.groups[4].id, honest.groups[-2].id
    assert not any("по вертикали" in x for x in
                   check_shift(_vertical(honest, gid, honest.dates[5:7]), previous=honest))
    one = _vertical(honest, gid, honest.dates[5:8])
    suspicions = check_shift(one, previous=honest)
    assert [x for x in suspicions if "по вертикали" in x] == [
        next(x for x in suspicions if honest.groups[4].name in x)
    ]
    with pytest.raises(SourceFormatChanged, match="по вертикали"):
        check_shift(_vertical(one, other, honest.dates[5:8]), previous=honest)


def test_vertical_shift_of_groups_sharing_a_column_is_one_shift():
    """КП-923 и КП-1124 делят колонку: съехавшая неделя в ней — у обеих
    групп, но это одна правка, а не две (25.09 17:32)."""
    honest = synthetic_sheet()
    a, b = honest.groups[4], honest.groups[5]
    honest.groups[5] = dataclasses.replace(b, column=a.column)
    honest.schedule[b.id] = copy.deepcopy(honest.schedule[a.id])
    both = _vertical(_vertical(honest, a.id, honest.dates[5:8]), b.id, honest.dates[5:8])
    assert len([x for x in check_shift(both, previous=honest) if "по вертикали" in x]) == 1


def test_teacher_names_in_place_of_subjects_are_a_row_shift():
    """Сдвиг на одну строку меняет местами строки пар и преподавателей:
    вместо названия — ФИО. Честно такого нет ни одной пары в день."""
    honest = synthetic_sheet()
    day = honest.dates[6]
    two = copy.deepcopy(honest)
    for g in honest.groups[:2]:
        first, *rest = two.schedule[g.id][day]
        two.schedule[g.id][day] = [
            dataclasses.replace(first, subject="Шелби Скотт Шеппардович"), *rest
        ]
    check_shift(two)
    three = copy.deepcopy(two)
    first, *rest = three.schedule[honest.groups[2].id][day]
    three.schedule[honest.groups[2].id][day] = [
        dataclasses.replace(first, subject="Пейдж М. Р."), *rest
    ]
    with pytest.raises(SourceFormatChanged, match="вместо названия ФИО"):
        check_shift(three)


def test_cells_in_the_empty_columns_of_a_block_are_a_shift(fixture_csv):
    """Вставка ячеек не на ширину блока уводит
    предмет в пустые колонки +1/+2. Одна случайная ячейка там бывает, пять —
    нет."""
    rows = collapse_export(read_csv(fixture_csv), FIXTURE.min_groups)
    lesson_rows = [i for i, r in enumerate(rows) if len(r) > 1 and r[1].strip().isdigit()]
    one = [list(r) for r in rows]
    one[lesson_rows[0]][3] = "з"
    parse_sheet(one, "фикстура", FIXTURE)
    for i in lesson_rows[:10]:
        rows[i][2:2] = [""]
    with pytest.raises(SourceFormatChanged, match="пустых колонок"):
        parse_sheet(rows, "фикстура", FIXTURE)


def test_halved_block_is_two_lessons_not_a_shift(fixture_csv):
    """Блок, поделённый пополам (подгруппы с разными языками: название и
    аудитория слева, название и аудитория справа), — две пары с одним
    номером, а не вставка ячеек, сколько бы таких строк ни было."""
    rows = collapse_export(read_csv(fixture_csv), FIXTURE.min_groups)
    lesson_rows = [i for i, r in enumerate(rows) if len(r) > 1 and r[1].strip().isdigit()]
    for i in lesson_rows[:6]:
        rows[i][2:6] = ["Иностранный язык, немецкий (Пр)", "55/1",
                        "Иностранный язык, английский (Пр)", "467"]
        rows[i + 1][2:6] = ["Миллер Д. Х.", "", "Уэллс Д. Р.", ""]
    snapshot = parse_sheet(rows, "фикстура", FIXTURE)
    halves = [
        sorted((l.room, l.teachers) for l in lessons if l.number == 1)
        for by_date in snapshot.schedule.values()
        for lessons in by_date.values()
        if any(l.room == "55/1" for l in lessons)
    ]
    assert halves and halves[0] == [("467", ("Уэллс Д. Р.",)), ("55/1", ("Миллер Д. Х.",))]


def test_left_half_alone_is_one_lesson_with_its_room(fixture_csv):
    """Подгруппа одного языка без второй: название в +0, аудитория в +1."""
    rows = collapse_export(read_csv(fixture_csv), FIXTURE.min_groups)
    lesson_rows = [i for i, r in enumerate(rows) if len(r) > 1 and r[1].strip().isdigit()]
    for i in lesson_rows[:6]:
        rows[i][2:6] = ["Иностранный язык, немецкий (Пр)", "55/1", "", ""]
        rows[i + 1][2:6] = ["Миллер Д. Х.", "", "", ""]
    snapshot = parse_sheet(rows, "фикстура", FIXTURE)
    assert snapshot.unread == {}
    found = [
        [(l.subject, l.room, l.teachers) for l in lessons if l.number == 1]
        for by_date in snapshot.schedule.values()
        for lessons in by_date.values()
        if any(l.room == "55/1" for l in lessons)
    ]
    assert found and found[0] == [("Иностранный язык, немецкий", "55/1", ("Миллер Д. Х.",))]


def test_two_cell_insertion_is_still_a_shift(fixture_csv):
    """Вставка на две ячейки тоже кладёт название в +2, но в +3 у неё пусто —
    это не половинки."""
    rows = collapse_export(read_csv(fixture_csv), FIXTURE.min_groups)
    lesson_rows = [i for i, r in enumerate(rows) if len(r) > 1 and r[1].strip().isdigit()]
    for i in lesson_rows[:10]:
        rows[i][2:2] = ["", ""]
    with pytest.raises(SourceFormatChanged, match="пустых колонок"):
        parse_sheet(rows, "фикстура", FIXTURE)


# --- Живой лист -------------------------------------------------------------

def _live(name: str) -> str:
    return gzip.decompress((FIXTURES / f"live-2026-09-18-{name}.csv.gz").read_bytes()).decode()


def _text(rows) -> str:
    buf = io.StringIO()
    csv.writer(buf, lineterminator="\n").writerows(rows)
    return buf.getvalue()


def _move_blocks(text, start, width, left=False):
    rows = read_csv(text)
    first = next(i for i, row in enumerate(rows) if row and row[0].startswith(TODAY.strftime("%d.%m.%Y")))
    end = start + 4 * width
    for row in rows[first:first + 12]:
        row[start:end] = row[start + 4:end] + [""] * 4 if left else [""] * 4 + row[start:end - 4]
    return _text(rows)


@pytest.mark.parametrize("left", [False, True])
@pytest.mark.parametrize("start, width, vacant", [
    (2, 2, False), (14, 2, False), (2, 3, False), (6, 3, False), (10, 3, False), (2, 2, True),
])
def test_short_shift_does_not_publish_another_groups_lessons(
    tmp_path, sheet, sent, fixture_csv, monkeypatch, start, width, vacant, left,
):
    store = SnapshotStore(tmp_path)
    r = Refresher(store, tmp_path)
    monkeypatch.setattr(refresher_mod, "teacher_evidence", lambda _: lambda day: [])
    if vacant:
        sheet["text"] = _move_blocks(fixture_csv, start if left else start + 4, 1)
    assert r.refresh(today=TODAY)
    before = store.snapshot
    end = start + 4 * width
    sheet["text"] = _move_blocks(fixture_csv, start, width, left)
    changed = r.refresh(today=TODAY)
    if width == 3:
        assert not changed and r.status == "stale" and store.snapshot is before
        assert "сдвиг колонок" in r.last_error
    else:
        assert changed
        assert store.snapshot.schedule == before.schedule
        for g in before.groups:
            assert (TODAY in store.snapshot.unread.get(g.id, {})) == (start <= g.column < end)
        assert r.refresh(today=TODAY, force=True)
        assert store.snapshot.schedule == before.schedule
    sheet["text"] = fixture_csv
    r.refresh(today=TODAY)
    assert r.status == "ok" and not store.snapshot.unread


@pytest.mark.parametrize("verdict", ["source", "target", "both", "duplicate"])
def test_short_shift_rechecked_when_only_teacher_sheet_changes(
    tmp_path, sheet, sent, fixture_csv, monkeypatch, verdict,
):
    store = SnapshotStore(tmp_path)
    r = Refresher(store, tmp_path)
    records = []
    monkeypatch.setattr(refresher_mod, "teacher_evidence", lambda _: lambda day: records)
    monkeypatch.setattr(r, "_look", lambda: None)
    assert r.refresh(today=TODAY)
    before = store.snapshot
    source, target = before.groups[:2]
    moved = before.schedule[source.id][TODAY]
    sheet["text"] = _move_blocks(fixture_csv, 2, 2)
    assert r.refresh(today=TODAY)
    pending = store.snapshot
    assert pending.unread
    for group in ([source, target] if verdict == "both" else [source if verdict == "source" else target]):
        for lesson in (moved[:1] * 2 if verdict == "duplicate" else moved):
            records.append(TeacherPair("", TODAY, lesson.number, lesson.subject, "", group.name))
    r.poll(dt.datetime.combine(TODAY, dt.time(12, 30)))
    if verdict == "source":
        assert r.status == "stale" and store.snapshot is pending and "сдвиг колонок" in r.last_error
        assert not r.refresh(today=TODAY)
        assert r.status == "stale" and store.snapshot is pending
    elif verdict == "target":
        assert r.status == "ok" and not store.snapshot.unread
        assert store.snapshot.schedule[target.id][TODAY] == moved
        assert not store.snapshot.schedule[source.id].get(TODAY)
        assert not r.refresh(today=TODAY)
    else:
        assert r.status == "ok" and store.snapshot.unread == pending.unread
        assert store.snapshot.schedule == before.schedule


@pytest.mark.parametrize("start, width", [(2, 2), (14, 2), (2, 3), (6, 3), (10, 3)])
def test_short_shift_on_first_read_only_isolates_strangers(
    tmp_path, sheet, sent, fixture_csv, monkeypatch, start, width,
):
    store = SnapshotStore(tmp_path)
    r = Refresher(store, tmp_path)
    monkeypatch.setattr(refresher_mod, "teacher_evidence", lambda _: lambda day: [])
    sheet["text"] = _move_blocks(fixture_csv, start, width)
    assert r.refresh(today=TODAY)
    first = store.snapshot
    affected = {g.id for g in first.groups if start <= g.column < start + 4 * width}
    assert first.unread == {gid: {TODAY: False} for gid in affected}
    assert all(not first.schedule[gid].get(TODAY) for gid in affected)
    assert r.refresh(today=TODAY, force=True)
    assert store.snapshot.unread == first.unread
    sheet["text"] = fixture_csv
    assert r.refresh(today=TODAY)
    assert not store.snapshot.unread
    for group in first.groups:
        if group.id not in affected:
            assert first.schedule[group.id] == store.snapshot.schedule[group.id]


def _insert(text: str, first: int, last: int, column: int, width: int) -> str:
    """«Вставить ячейки, сдвиг вправо» на строках листа first..last."""
    rows = read_csv(text)
    for i in range(first - 1, last):
        rows[i][column:column] = [""] * width
    return _text(rows)


@pytest.fixture(scope="module")
def live():
    today = dt.date(2026, 9, 18)
    before = parse_export(_live("1700"), "лист", "656498718", around=today)
    after_text = _live("2120")
    after = parse_export(after_text, "лист", "656498718", around=today)
    return before, after, after_text, today


def test_live_versions_are_honest(live):
    """Честная сторона на живом листе: версия, в которой впервые пришла
    неделя 21–26.09, против прежней — не сдвиг."""
    before, after, _, _ = live
    check_shift(after, seed=shift_seed(before, after), previous=before)


def test_live_new_week_with_three_inserted_blocks_is_rejected(live):
    """Неделя пришла сразу со вставкой
    трёх блоков — 98 групп с чужими парами при ok. Прежней версии у этих дат
    нет, ловит история."""
    before, _, text, today = live
    with pytest.raises(SourceFormatChanged, match="по истории групп"):
        # Уже разбор зовёт ту же проверку — без прежней версии.
        bad = parse_export(
            _insert(text, *NEW_WEEK, BLOCKS[84], 12), "лист", "656498718", around=today
        )
        check_shift(bad, seed=shift_seed(before, bad), previous=before)


def test_live_edit_with_one_inserted_block_is_rejected(live):
    """Случай «а»: вставка одного блока у правого края на уже выложенной
    неделе — 18 групп. По истории — 4–5 голосов, против прежней версии — 15."""
    _, after, text, today = live
    bad = parse_export(
        _insert(text, *NEW_WEEK, BLOCKS[153], 4), "лист", "656498718", around=today
    )
    with pytest.raises(SourceFormatChanged, match="против прежней версии"):
        check_shift(bad, seed=shift_seed(after, bad), previous=after)


def test_live_one_cell_insertion_is_rejected_by_the_parse(live):
    """Вставка одной ячейки на строках одного дня — все группы получают
    номера аудиторий соседа вместо предметов."""
    _, _, text, today = live
    with pytest.raises(SourceFormatChanged, match="пустых колонок"):
        parse_export(_insert(text, 214, 225, 2, 1), "лист", "656498718", around=today)


def test_lesson_numbers_are_part_of_the_vertical_check():
    """Сверка по вертикали сравнивает пары без номера: у съехавшей он другой."""
    a = Lesson(number=3, subject="Физика", teachers=("Марс И. Ш.",), room="272")
    from whensclass.parser.shift import _same_but_number

    assert _same_but_number(a, dataclasses.replace(a, number=2))
    assert not _same_but_number(a, dataclasses.replace(a, number=2, room="273"))


def test_vertical_shift_of_many_groups_on_one_day_is_rejected():
    """Сдвиг по вертикали только в последнем дне листа: у группы один день, но
    групп много. Честно — до четырёх групп за день, десять — сдвиг."""
    honest = synthetic_sheet()
    day = honest.dates[8:9]
    few, many = copy.deepcopy(honest), copy.deepcopy(honest)
    for g in honest.groups[:9]:
        few = _vertical(few, g.id, day)
    check_shift(few, previous=honest)
    for g in honest.groups[:10]:
        many = _vertical(many, g.id, day)
    with pytest.raises(SourceFormatChanged, match="у 10 групп"):
        check_shift(many, previous=honest)


# --- Кому не слать уведомления: соседи и вертикаль ---------------------------

def _with_shared_column(snapshot):
    """Вторая группа в колонке Г-1 — как «ДП-923 и ДП-1124»."""
    from whensclass.domain.models import GroupRef

    first = snapshot.groups[1]
    snapshot.groups.insert(2, GroupRef(name="Г-1б", id="g-1b", column=first.column))
    snapshot.schedule["g-1b"] = copy.deepcopy(snapshot.schedule[first.id])
    return snapshot


def test_neighbour_lessons_reach_every_group_of_a_shared_column():
    from whensclass.parser.shift import neighbour_runs

    honest = _with_shared_column(synthetic_sheet())
    moved = shifted(honest, [0, 1], 2, since=7)
    moved.schedule["g-1b"] = copy.deepcopy(moved.schedule["g-1"])
    assert neighbour_runs(moved, honest, honest.dates[7]) == {"g-0", "g-1", "g-1b"}


def test_vertical_shift_names_every_group_of_its_column():
    from whensclass.parser.shift import vertical_groups

    honest = _with_shared_column(synthetic_sheet())
    moved = copy.deepcopy(honest)
    # Съехала колонка, а сверка видит это у одной группы — назвать надо обе.
    for day in honest.dates[5:]:
        moved.schedule["g-1"][day] = [
            dataclasses.replace(x, number=x.number + 1) for x in honest.schedule["g-1"][day]
        ]
    assert vertical_groups(moved, honest) == {"g-1", "g-1b"}


@pytest.mark.parametrize("text, head", [
    ("Дисциплина Преподаватель ИСП-924/1", (True, "ИСП-924/1")),
    # Опечатка, другая форма, латинская «a» — та же шапка: иначе группа молча
    # уходит из снимка при ok.
    ("Дисциплна Преподаватель ИСП-924/1", (True, "ИСП-924/1")),
    ("Дисциплины Преподаватели ИСП-924/1", (True, "ИСП-924/1")),
    ("Дисциплинa Преподаватель ИСП-924/1", (True, "ИСП-924/1")),
    ("Дисциплина", (True, None)),
    ("Физика Преподаватель ИСП-924/1", (False, None)),
])
def test_block_head_survives_a_typo_in_its_words(text, head):
    from whensclass.parser.groups import _block_head

    assert _block_head(text) == head


def test_bare_practice_on_neighbours_is_not_a_shift(fixture_csv):
    """«Учебная практика» без преподавателя и аудитории колледж пишет одинаково
    группам подряд: совпадение с соседом — не сдвиг, ни для отказа, ни для рассылки."""
    from whensclass.domain.models import Lesson
    from whensclass.parser.export import parse_csv
    from whensclass.parser.shift import neighbour_runs

    before = parse_csv(fixture_csv, "ф", FIXTURE)
    after = parse_csv(fixture_csv, "ф", FIXTURE)
    day = after.dates[2]
    groups = [g.id for g in after.groups][:4]
    for gid in groups:
        after.schedule[gid][day] = [Lesson(number=1, subject="Учебная практика")]
        before.schedule[gid][day] = []
    assert neighbour_runs(after, before, day) == set()
    # Практика стояла у первых двух и продлена на следующих: у новых — пара
    # соседа, но узнать по ней сдвиг нельзя.
    for i, gid in enumerate(groups):
        before.schedule[gid][day] = (
            [Lesson(number=1, subject="Учебная практика")] if i < 2
            else [Lesson(number=1, subject=f"Предмет {i}", teachers=(f"Иванов {i}",), room=str(270 + i))]
        )
    assert neighbour_runs(after, before, day) == set()

    # Пары с преподавателем и аудиторией, съехавшие на соседа, — по-прежнему сдвиг.
    def lesson(i):
        return Lesson(number=1, subject=f"Предмет {i}", teachers=(f"Иванов {i}",), room=str(270 + i))

    for i, gid in enumerate(groups):
        before.schedule[gid][day] = [lesson(i)]
        after.schedule[gid][day] = [lesson(i - 1)] if i else []
    assert set(groups[1:]) <= neighbour_runs(after, before, day)
