"""Бот ВКонтакте: поиск группы, раскладка расписания и обработка сообщений.

Без сети: обращений к VK нет — клиент подменяется, отправка перехватывается.
"""

import datetime as dt
import json
import logging
from types import SimpleNamespace
from urllib.parse import parse_qs

import httpx
import pytest

from whensclass.config import settings
from whensclass.domain.models import GroupRef, Lesson, Snapshot
from whensclass.domain.teachers import build_index
from whensclass.service.clock import _today
from whensclass.vk.bot import VkBot, VkError
from whensclass.vk.render import (
    HELP_TEXT,
    SOURCE_LINE,
    find_group,
    normalize,
    payload_text,
    reply_text,
    schedule_text,
)
from whensclass.vk.sections import retake_text, room_text, rooms_overview

GENERATED = dt.datetime(2026, 9, 7, 3, 32, 11, tzinfo=dt.UTC)
MONDAY = dt.date(2026, 9, 7)
TUESDAY = dt.date(2026, 9, 8)


def group(name: str, gid: str) -> GroupRef:
    return GroupRef(name=name, id=gid, column=0)


def make_snapshot(groups, schedule, dates, unread=None, bells=None) -> Snapshot:
    snap = Snapshot(sheet_title="лист", groups=groups, dates=dates)
    snap.schedule = schedule
    if unread is not None:
        snap.unread = unread
    if bells is not None:
        snap.bells = bells
    return snap


class FakeStore:
    def __init__(self, snapshot=None, generated=None):
        self.snapshot = snapshot
        self.generated = generated

    def read_view(self, include_teachers=False):
        teachers = build_index(self.snapshot) if self.snapshot and include_teachers else None
        return self.snapshot, self.generated, teachers

    def known_teacher(self, _):
        return None


def test_standalone_reader_tracks_changed_snapshot_without_writing(tmp_path, monkeypatch):
    from whensclass.vk import __main__ as reader

    snapshot = tmp_path / "snapshot.json"
    payload = {"generated": "2026-12-13T01:00:00Z", "snapshot": {
        "sheet_title": "Группы", "groups": [{"name": "А", "id": "a", "column": 2}],
        "dates": ["2026-12-14"], "schedule": {"a": {}}}}
    snapshot.write_text(json.dumps(payload))
    (tmp_path / "retakes.json").write_text('{"rows":[]}')
    names = []

    wakeups = iter((False, True))

    class Reader:
        def __init__(self, store, stop, **options):
            self.store = store
            self.retakes = options["retakes"]

        def start(self):
            names.append(self.store.snapshot.groups[0].name)
            payload["snapshot"]["groups"][0]["name"] = "Б"
            replacement = tmp_path / "new"
            replacement.write_text(json.dumps(payload))
            replacement.replace(snapshot)
            (tmp_path / "retakes.json").write_text('{"rows":[1]}')

        def shutdown(self):
            names.append(self.store.snapshot.groups[0].name)
            assert self.retakes.payload == {"rows": [1]}

    monkeypatch.setattr(reader, "Event", lambda: SimpleNamespace(wait=lambda _: next(wakeups)))
    monkeypatch.setattr(reader, "signal", SimpleNamespace(SIGINT=2, SIGTERM=15, signal=lambda *_: None))
    monkeypatch.setattr(reader, "VkBot", Reader)
    monkeypatch.setattr(settings, "vk_token", "test")
    reader.main(tmp_path)
    assert names == ["А", "Б"]
    assert set(tmp_path.iterdir()) == {snapshot, tmp_path / "retakes.json"}


# --- нормализация и поиск -----------------------------------------------------


def test_normalize():
    assert normalize("ИСП-924/2") == "исп-924-2"
    assert normalize("исп 924 2") == "исп-924-2"
    assert normalize("  Ё-группа//  ") == "е-группа"


def test_find_group_exact_name():
    snap = make_snapshot([group("ИСП-924/2", "isp-924-2")], {}, [MONDAY])
    found = find_group(snap, "ИСП-924/2")
    assert found.kind == "group"
    assert found.group.id == "isp-924-2"


def test_find_group_messy_input():
    snap = make_snapshot([group("ИСП-924/2", "isp-924-2")], {}, [MONDAY])
    assert find_group(snap, "исп 924 2").group.id == "isp-924-2"


def test_find_group_ambiguous():
    snap = make_snapshot(
        [group("ИСП-924/1", "isp-924-1"), group("ИСП-924/2", "isp-924-2")],
        {},
        [MONDAY],
    )
    found = find_group(snap, "924")
    assert found.kind == "ambiguous"
    assert set(found.names) == {"ИСП-924/1", "ИСП-924/2"}


def test_find_group_many():
    groups = [group(f"Г-{n}", f"g-{n}") for n in range(11)]
    snap = make_snapshot(groups, {}, [MONDAY])
    assert find_group(snap, "г").kind == "many"


def test_find_group_garbage():
    snap = make_snapshot([group("ИСП-924/2", "isp-924-2")], {}, [MONDAY])
    assert find_group(snap, "бла-бла").kind == "help"


def test_find_group_как_пишут_люди():
    # Подсказка обещает: регистр, пробелы и дефисы не важны.
    snap = make_snapshot([group("ИСП-924/1", "isp-924-1")], {}, [MONDAY])
    assert find_group(snap, "исп 924 1").kind == "group"
    assert find_group(snap, "ИСП 924-1").kind == "group"
    assert find_group(snap, "исп-924/1").kind == "group"


def test_find_group_greeting():
    snap = make_snapshot([group("ИСП-924/2", "isp-924-2")], {}, [MONDAY])
    assert find_group(snap, "/start").kind == "help"
    assert find_group(snap, "расписание").kind == "help"


def test_reply_garbage_is_help():
    snap = make_snapshot([group("ИСП-924/2", "isp-924-2")], {}, [MONDAY])
    assert reply_text(snap, find_group(snap, "блабла"), GENERATED, GENERATED) == HELP_TEXT


def test_reply_ambiguous_lists_names():
    snap = make_snapshot(
        [group("ИСП-924/1", "isp-924-1"), group("ИСП-924/2", "isp-924-2")],
        {},
        [MONDAY],
    )
    text = reply_text(snap, find_group(snap, "924"), GENERATED, GENERATED)
    assert "ИСП-924/1" in text
    assert "ИСП-924/2" in text


# --- раскладка расписания -----------------------------------------------------


def test_render_ordinary_day():
    g = group("ИСП-924/2", "isp-924-2")
    snap = make_snapshot(
        [g],
        {
            "isp-924-2": {
                MONDAY: [
                    Lesson(number=1, subject="Математика", kind="Лек",
                           teachers=("Иванова И.И.",), room="305")
                ],
                TUESDAY: [
                    Lesson(number=2, subject="Физика", kind="Пр",
                           teachers=("Петров П.П.",), room="272")
                ],
            }
        },
        [MONDAY, TUESDAY],
    )
    text = schedule_text(snap, g, GENERATED, MONDAY)
    assert "ИСП-924/2" in text
    assert "Сегодня, пн 7.9" in text
    assert "Завтра, вт 8.9" in text
    assert "1) 09:00–10:30 Математика (Лек) · каб. 305 · Иванова И.И." in text
    assert "2) 10:40–12:10 Физика (Пр) · каб. 272 · Петров П.П." in text
    assert text.endswith(SOURCE_LINE)


def test_render_online():
    g = group("ИСП-924/2", "isp-924-2")
    snap = make_snapshot(
        [g],
        {"isp-924-2": {MONDAY: [
            Lesson(number=1, subject="Математика", online=True, url="https://example.com/r")
        ]}},
        [MONDAY],
    )
    text = schedule_text(snap, g, GENERATED, MONDAY)
    assert "онлайн" in text
    assert "каб." not in text
    assert "https://example.com/r" in text


@pytest.mark.parametrize(("lessons", "expected"), [
    (None, "Выходной"),
    ([Lesson(1, "Математика")], "Математика"),
])
def test_sunday_is_a_day_off_unless_schedule_has_lessons(lessons, expected):
    saturday = dt.date(2026, 12, 12)
    sunday = saturday + dt.timedelta(days=1)
    g = group("ИСП-924/2", "isp-924-2")
    schedule = {g.id: {sunday: lessons}} if lessons else {}
    snap = make_snapshot([g], schedule, [saturday, sunday] if lessons else [saturday])
    text = schedule_text(snap, g, GENERATED, saturday, view="tomorrow")
    assert "Завтра, вс 13.12" in text
    assert expected in text
    assert "Расписание ещё не опубликовано" not in text


def test_render_cancelled():
    g = group("ИСП-924/2", "isp-924-2")
    snap = make_snapshot(
        [g],
        {"isp-924-2": {MONDAY: [Lesson(number=1, subject="Математика", cancelled=True)]}},
        [MONDAY],
    )
    assert "отменена" in schedule_text(snap, g, GENERATED, MONDAY)


def test_render_empty_day():
    g = group("ИСП-924/2", "isp-924-2")
    snap = make_snapshot(
        [g],
        {"isp-924-2": {TUESDAY: [Lesson(number=1, subject="Математика")]}},
        [MONDAY, TUESDAY],
    )
    text = schedule_text(snap, g, GENERATED, MONDAY)
    assert "Сегодня, пн 7.9" in text
    assert "Пар нет" in text


def test_render_unread_missing():
    target = group("ИСП-924/2", "isp-924-2")
    others = [group(f"Г-{n}", f"g-{n}") for n in range(2)]
    schedule = {g.id: {} for g in [target, *others]}
    schedule["isp-924-2"][MONDAY] = [Lesson(number=1, subject="Математика")]
    for g in others:
        schedule[g.id][MONDAY] = [Lesson(number=1, subject="А")]
        schedule[g.id][TUESDAY] = [Lesson(number=1, subject="Б")]
    snap = make_snapshot(
        [target, *others],
        schedule,
        [MONDAY, TUESDAY],
        unread={"isp-924-2": {TUESDAY: False}},
    )
    text = schedule_text(snap, target, GENERATED, MONDAY)
    assert "Завтра, вт 8.9" in text
    assert "Не прочитан" in text
    assert "Пар нет" not in text


def test_render_unread_kept():
    g = group("ИСП-924/2", "isp-924-2")
    snap = make_snapshot(
        [g],
        {"isp-924-2": {MONDAY: [Lesson(number=1, subject="Математика")]}},
        [MONDAY],
        unread={"isp-924-2": {MONDAY: True}},
    )
    text = schedule_text(snap, g, GENERATED, MONDAY)
    assert "Не прочитан, показано прежнее" in text
    assert "Математика" in text


def test_render_day_without_coverage():
    g = group("ИСП-924/2", "isp-924-2")
    snap = make_snapshot(
        [g],
        {"isp-924-2": {TUESDAY: [Lesson(number=1, subject="Математика")]}},
        [TUESDAY],
    )
    text = schedule_text(snap, g, GENERATED, MONDAY)
    assert "Сегодня, пн 7.9" in text
    assert "Расписание ещё не опубликовано" in text
    assert "Завтра, вт 8.9" in text
    assert "Математика" in text


def test_render_truncates_long():
    g = group("ИСП-924/2", "isp-924-2")

    def lessons():
        return [
            Lesson(number=(i % 6) + 1, subject=f"Предмет с длинным названием номер {i}",
                   kind="Лек", teachers=("Иванов И.И.",), room="305")
            for i in range(40)
        ]

    snap = make_snapshot(
        [g],
        {"isp-924-2": {MONDAY: lessons(), TUESDAY: lessons()}},
        [MONDAY, TUESDAY],
    )
    text = schedule_text(snap, g, GENERATED, MONDAY)
    assert len(text) <= 4096
    assert "…" in text
    assert "Сегодня, пн 7.9" in text
    assert "Завтра, вт 8.9" in text
    assert text.endswith(SOURCE_LINE)


# --- обработка message_new ----------------------------------------------------


@pytest.mark.parametrize(("state", "label"), [
    ("practice", "Практика"), ("session", "Сессия"), ("holidays", "Каникулы"),
])
def test_calendar_only_day_is_shown(state, label):
    g = group("ИСП-924/2", "isp-924-2")
    snap = make_snapshot([g], {}, [MONDAY])
    text = schedule_text(snap, g, GENERATED, MONDAY, view="today",
                         calendar={MONDAY.isoformat(): state})
    assert label in text
    assert "Пар нет" not in text
    assert "ещё не опубликовано" not in text
    assert "Завтра" not in text


def test_exams_use_marks_in_published_schedule():
    g = group("ИСП-924/2", "isp-924-2")
    snap = make_snapshot([g], {g.id: {TUESDAY: [
        Lesson(1, "Подготовка к экзамену"),
        Lesson(2, "Физика (экзамен)", room="105"),
        Lesson(3, "Логика ЭКЗАМЕН", cancelled=True),
        Lesson(4, "Математика", kind="Экзамен", room="303"),
    ]}}, [MONDAY, TUESDAY])
    text = schedule_text(snap, g, GENERATED, MONDAY, view="exams", now=GENERATED)
    assert "вт, 08.09" in text
    assert "10:40–12:10 Физика (экзамен) · каб. 105" in text
    assert "Математика (Экзамен) · каб. 303" in text
    assert "Подготовка" not in text
    assert "Логика" not in text


def test_handle_replies_to_from_id(monkeypatch):
    g = group("ИСП-924/2", "isp-924-2")
    snap = make_snapshot([g], {"isp-924-2": {}}, [MONDAY])
    bot = VkBot(FakeStore(snap, GENERATED))
    sent = []
    monkeypatch.setattr(bot, "_send", lambda *args: sent.append(args))
    bot._handle({"type": "message_new",
                 "object": {"message": {"text": "ИСП-924/2", "from_id": 123, "peer_id": 123}}})
    assert len(sent) == 1
    assert sent[0][0] == 123
    assert "ИСП-924/2" in sent[0][1]


def test_button_reuses_group_and_shows_current_notice(monkeypatch, tmp_path):
    today = _today()
    tomorrow = today + dt.timedelta(days=1)
    g = group("ИСП-924/2", "isp-924-2")
    snap = make_snapshot([g], {}, [today, tomorrow])
    calendar = {g.id: {tomorrow.isoformat(): "practice"}}
    bot = VkBot(FakeStore(snap, GENERATED), calendar_states=calendar.get, notice_dir=tmp_path)
    calls = []
    monkeypatch.setattr(bot, "_call", lambda method, params: calls.append(params) or {})

    def message(**fields):
        bot._handle({"type": "message_new", "object": {"message": {"from_id": 42, **fields}}})
        return calls[-1]

    def notice(until):
        (tmp_path / "notice.json").write_text(json.dumps({"text": "Вход со двора", "until": until}))

    notice("2099-12-13T23:59:00+07:00")
    first = message(text=g.name)
    assert first["message"].startswith("Важно: Вход со двора")
    keyboard = json.loads(first["keyboard"])
    assert keyboard["inline"] is True
    buttons = [button["action"] for row in keyboard["buttons"] for button in row]
    assert [button["label"] for button in buttons] == [
        "Сегодня", "Завтра", "Пересдачи", "Экзамены", "Аудитории",
    ]
    assert all(button["type"] == "text" for button in buttons)
    assert json.loads(buttons[1]["payload"]) == {"view": "tomorrow", "group": g.id}

    notice("2000-12-13T23:59:00+07:00")
    second = message(text="Завтра", payload=buttons[1]["payload"])
    assert second["peer_id"] == 42
    assert g.name in second["message"]
    assert "Завтра" in second["message"]
    assert "Практика" in second["message"]
    assert "Сегодня" not in second["message"]
    assert "Вход со двора" not in second["message"]


def test_old_button_requires_exact_group_id(monkeypatch):
    g = group("ИСП-924/2", "isp-924-2")
    bot = VkBot(FakeStore(make_snapshot([g], {}, [MONDAY]), GENERATED))
    sent = []
    monkeypatch.setattr(bot, "_send", lambda *args: sent.append(args))
    bot._handle({
        "type": "message_new", "object": {"message": {
            "from_id": 42, "text": "Сегодня", "payload": '{"view":"today","group":"isp-924"}',
        }},
    })
    assert "Этой группы больше нет" in sent[0][1]
    assert sent[0][2] is None


def test_old_next_button_opens_retakes_and_search_hides_past_dates(monkeypatch):
    today = _today()
    yesterday = (today - dt.timedelta(days=1)).isoformat()
    g = group("ИСП-924/2", "isp-924-2")
    payload = {"rows": [
        {"teacher": "Иванова И.И.", "room": "305", "slots": [
            {"from": yesterday, "to": yesterday, "time": "09:00"},
            {"from": today.isoformat(), "to": today.isoformat(), "time": "13:30"},
        ]},
        {"teacher": "Петров П.П.", "room": "222", "dates": "Уточнить", "time": ""},
    ]}
    bot = VkBot(FakeStore(make_snapshot([g], {}, [today]), GENERATED),
                retakes=SimpleNamespace(payload=payload))
    sent = []
    monkeypatch.setattr(bot, "_send", lambda *args: sent.append(args))
    bot._handle({"type": "message_new", "object": {"message": {
        "from_id": 42, "text": "Следующая пара", "payload": '{"view":"next","group":"isp-924-2"}',
    }}})
    assert sent[-1][1].startswith("Пересдачи")
    assert "13:30" in sent[-1][1]
    assert "09:00" not in sent[-1][1]
    assert "Петров" in sent[-1][1]
    bot._handle({"type": "message_new", "object": {"message": {
        "from_id": 42, "text": "пересдачи Иванова",
    }}})
    assert "305" in sent[-1][1]
    assert "Петров" not in sent[-1][1]


def test_teacher_and_room_use_shared_schedule_data(monkeypatch):
    today = _today()
    g = group("ИСП-924/2", "isp-924-2")
    snap = make_snapshot([g], {g.id: {today: [
        Lesson(1, "Алгебра", teachers=("Кедрова Анна Ильинична",), room="305"),
        Lesson(2, "Отменённая", teachers=("Кедрова Анна Ильинична",), room="305", cancelled=True),
        Lesson(3, "Онлайн", teachers=("Кедрова Анна Ильинична",), room="305", online=True),
    ]}}, [today], bells={today: {"1": ["08:20", "09:50"]}})
    bot = VkBot(FakeStore(snap, GENERATED))
    sent = []
    monkeypatch.setattr(bot, "_send", lambda *args: sent.append(args))

    def message(text, payload=None):
        bot._handle({"type": "message_new", "object": {"message": {
            "from_id": 42, "text": text, "payload": payload,
        }}})
        _, reply, keyboard = sent[-1]
        actions = [item["action"] for row in json.loads(keyboard)["buttons"] for item in row]
        return reply, {action["label"]: action["payload"] for action in actions}

    teacher, teacher_buttons = message("преподаватель Кедрова")
    assert "Кедрова Анна Ильинична" in teacher
    assert "08:20–09:50 Алгебра · каб. 305 · ИСП-924/2" in teacher
    direct, direct_buttons = message("Кедрова Анна Ильинична")
    assert direct == teacher and direct_buttons == teacher_buttons
    assert message("Кедрова Ан")[0] == teacher
    assert json.loads(teacher_buttons["Сегодня"])["teacher"]
    assert message("преподаватель Кедрова А.И.")[0] == teacher
    assert "Завтра" not in message("Сегодня", teacher_buttons["Сегодня"])[0]
    overview, overview_buttons = message("Аудитории", teacher_buttons["Аудитории"])
    assert "Свободные аудитории" in overview
    assert "Заняты: 305" in overview
    assert message("1-я пара", overview_buttons["1-я пара"])[0] == overview
    room, room_buttons = message("аудитория 305")
    assert "08:20–09:50 · Алгебра · ИСП-924/2" in room
    assert "Отменённая" not in room and "Онлайн" not in room
    assert "ещё не опубликовано" in message("Завтра", room_buttons["Завтра"])[0]


def test_partial_teacher_name_asks_which_person(monkeypatch):
    today = _today()
    g = group("ИСП-924/2", "isp-924-2")
    snap = make_snapshot([g], {g.id: {today: [
        Lesson(1, "Алгебра", teachers=("Кедрова Анна Ильинична",)),
        Lesson(2, "История", teachers=("Кедрова Алла Сергеевна",)),
        Lesson(3, "Физика", teachers=("Соснова Анна Ильинична",)),
    ]}}, [today])
    bot = VkBot(FakeStore(snap, GENERATED))
    sent = []
    monkeypatch.setattr(bot, "_send", lambda *args: sent.append(args))
    def message(text, payload=None):
        bot._handle({"type": "message_new", "object": {"message": {
            "from_id": 42, "text": text, "payload": payload,
        }}})
        return sent[-1][1:]

    reply, keyboard = message("Кедров")
    assert "Уточните имя преподавателя" in reply
    assert "Кедрова Анна Ильинична" in reply
    assert "Кедрова Алла Сергеевна" in reply
    actions = [item["action"] for row in json.loads(keyboard)["buttons"] for item in row]
    assert [action["label"] for action in actions] == [
        "Кедрова Алла Сергеевна", "Кедрова Анна Ильинична",
    ]
    assert message("Анна")[0].startswith("Кедрова Анна Ильинична")
    assert message(actions[0]["label"], actions[0]["payload"])[0].startswith(
        "Кедрова Алла Сергеевна",
    )


def test_group_clarification_uses_only_recent_choices_for_the_same_user(monkeypatch):
    groups = [
        group("ИСП-923", "isp-923"), group("ИСП-1124", "isp-1124"),
        group("ИСП-924/1", "isp-924-1"), group("ИСП-924/2", "isp-924-2"),
        *[group(f"Группа-{n}-924", f"other-{n}-924") for n in range(10)],
    ]
    bot = VkBot(FakeStore(make_snapshot(groups, {}, [_today()]), GENERATED))
    clock = SimpleNamespace(monotonic=lambda: 0)
    monkeypatch.setattr("whensclass.vk.bot.time", clock)
    sent = []
    monkeypatch.setattr(bot, "_send", lambda *args: sent.append(args))

    def message(text, peer_id=42, payload=None):
        bot._handle({"type": "message_new", "object": {"message": {
            "from_id": peer_id, "text": text, "payload": payload,
        }}})
        return sent[-1][1:]

    message("исп")
    assert "слишком много групп" in message("924", peer_id=43)[0]
    reply, keyboard = message("924")
    assert "ИСП-924/1" in reply and "ИСП-924/2" in reply
    assert "Группа-" not in reply
    actions = [item["action"] for row in json.loads(keyboard)["buttons"] for item in row]
    assert [action["label"] for action in actions] == ["ИСП-924/1", "ИСП-924/2"]
    assert message("/2")[0].startswith("ИСП-924/2\n")
    assert message(actions[0]["label"], payload=actions[0]["payload"])[0].startswith("ИСП-924/1\n")
    message("исп")
    clock.monotonic = lambda: 121
    assert "слишком много групп" in message("924")[0]


def test_rooms_overview_only_marks_rooms_free_when_schedule_is_complete():
    g = group("ИСП-924/2", "isp-924-2")
    other = group("ИСП-924/1", "isp-924-1")
    snap = make_snapshot([g, other], {g.id: {MONDAY: [
        Lesson(1, "Алгебра", room="305"), Lesson(2, "История", room="305"),
        Lesson(3, "Алгебра", room="306"), Lesson(4, "История", room="306"),
    ]}, other.id: {}}, [MONDAY])
    reply, _, _ = rooms_overview(snap, GENERATED, MONDAY, "1", None)
    assert "Свободные аудитории: 306" in reply
    assert "Заняты: 305" in reply
    snap.unread[other.id] = {MONDAY: False}
    reply, _, _ = rooms_overview(snap, GENERATED, MONDAY, "1", None)
    assert "Свободные аудитории: 306" not in reply
    assert "Свободные аудитории не подтверждены" in reply
    assert "Заняты: 305" in reply


def test_handle_ignores_community(monkeypatch):
    bot = VkBot(FakeStore())
    sent = []
    monkeypatch.setattr(bot, "_send", lambda peer_id, message: sent.append((peer_id, message)))
    bot._handle({"type": "message_new",
                 "object": {"message": {"text": "привет", "from_id": -123456789}}})
    assert sent == []


def test_handle_ignores_empty_text(monkeypatch):
    bot = VkBot(FakeStore())
    sent = []
    monkeypatch.setattr(bot, "_send", lambda peer_id, message: sent.append((peer_id, message)))
    bot._handle({"type": "message_new", "object": {"message": {"text": "   ", "from_id": 5}}})
    assert sent == []


@pytest.mark.parametrize(("response", "confirmed"), [
    ({}, False), ({"response": True}, False), ({"response": 0}, False), ({"response": 1}, True),
])
def test_send_includes_random_id_and_peer(monkeypatch, caplog, response, confirmed):
    bot = VkBot(FakeStore())
    calls = []
    monkeypatch.setattr(bot, "_call",
                        lambda method, params: calls.append((method, params)) or response)
    with caplog.at_level(logging.INFO):
        bot._send(42, "привет")
    assert len(calls) == 1
    method, params = calls[0]
    assert method == "messages.send"
    assert params["peer_id"] == 42
    assert params["message"] == "привет"
    assert isinstance(params["random_id"], int)
    expected_log = (
        "messages.send подтвердил отправку" if confirmed else "messages.send не подтвердил отправку"
    )
    assert expected_log in caplog.text


def test_send_retries_on_too_many_requests(monkeypatch):
    bot = VkBot(FakeStore())
    monkeypatch.setattr(bot.stop, "wait", lambda _: False)
    calls = []

    def fail(method, params):
        calls.append(params)
        raise VkError(method, 6, "too many requests")

    monkeypatch.setattr(bot, "_call", fail)
    bot._send(42, "привет")
    assert len(calls) == 2  # первая попытка и один повтор
    assert calls[0]["random_id"] == calls[1]["random_id"]


def test_пробельный_токен_бота_не_поднимает(monkeypatch):
    """«Пусто — бота нет» верно и для строки из пробелов.

    Незакавыченное значение systemd обрезает сам, а в кавычках хвост остаётся;
    такой «токен» поднимал бота, который вечно писал ошибку в журнал.
    """
    from whensclass.config import Settings

    for raw in ("", " ", "\n", "\t", "  \n "):
        assert Settings(_env_file=None, vk_token=raw).vk_token is None
    # Верный токен с хвостом остаётся токеном, но без хвоста.
    assert Settings(_env_file=None, vk_token=" tok\n").vk_token == "tok"
    # Значение из окружения обрезается так же, как заданное руками.
    monkeypatch.setenv("WHENSCLASS_VK_TOKEN", "  ")
    assert Settings(_env_file=None).vk_token is None


def test_error_log_has_no_token_or_url(caplog, monkeypatch):
    monkeypatch.setattr(settings, "vk_token", "SECRET_TOKEN_123")
    bot = VkBot(FakeStore())
    monkeypatch.setattr(bot, "_call",
                        lambda method, params: (_ for _ in ()).throw(VkError(method, 10, "error")))
    with caplog.at_level(logging.WARNING):
        bot._send(42, "привет")
    assert "SECRET_TOKEN_123" not in caplog.text
    assert "api.vk.com" not in caplog.text
    assert "https://" not in caplog.text
    assert "http://" not in caplog.text


def test_call_network_error_has_no_url(monkeypatch):
    monkeypatch.setattr(settings, "vk_token", "SECRET_TOKEN_123")
    bot = VkBot(FakeStore())

    def handler(request):
        raise httpx.ConnectError("connection failed", request=request)

    bot._client = httpx.Client(transport=httpx.MockTransport(handler))
    with pytest.raises(VkError) as exc_info:
        bot._call("messages.send", {"peer_id": 1})
    assert "SECRET_TOKEN_123" not in str(exc_info.value)
    assert "api.vk.com" not in str(exc_info.value)


# --- остановка потока ---------------------------------------------------------


def test_incomplete_long_poll_parameters_are_fetched_again(monkeypatch):
    bot = VkBot(FakeStore())
    replies = iter([
        {"response": {"ts": "1"}},
        {"response": {"server": "https://example.test/poll", "key": "test", "ts": "2"}},
    ])
    monkeypatch.setattr(bot, "_call", lambda *args: next(replies))
    polled = []
    monkeypatch.setattr(bot, "_long_poll", lambda: polled.append(bot._ts))
    with pytest.raises(VkError):
        bot._step()
    assert bot._ts is None
    bot._step()
    assert polled == ["2"]


def test_json_http_failure_keeps_the_long_poll_cursor():
    bot = VkBot(FakeStore())
    bot._server, bot._key, bot._ts = "https://example.test/poll", "test", "1"
    bot._client.close()
    with httpx.Client(transport=httpx.MockTransport(lambda _: httpx.Response(503, json={"error": "busy"}))) as client:
        bot._client = client
        with pytest.raises(VkError):
            bot._long_poll()
    assert bot._ts == "1"


def test_one_bad_event_does_not_drop_the_rest_of_a_long_poll_batch(monkeypatch):
    bot = VkBot(FakeStore())
    bot._server, bot._key, bot._ts = "https://example.test/poll", "test", "1"
    bot._client.close()
    good = {"type": "message_new", "object": {"message": {"text": "расписание", "from_id": 42}}}
    bad = {"type": "message_new", "object": ["неполное событие"]}
    sent = []
    monkeypatch.setattr(bot, "_send", lambda peer_id, *_: sent.append(peer_id))
    with httpx.Client(transport=httpx.MockTransport(
        lambda _: httpx.Response(200, json={"ts": "2", "updates": [bad, good]}),
    )) as client:
        bot._client = client
        bot._long_poll()
    assert bot._ts == "2"
    assert sent == [42]


def test_run_recovers_then_stops_on_event(monkeypatch):
    bot = VkBot(FakeStore())
    bot._backoff = 0.0
    calls = []

    def step():
        calls.append(1)
        if len(calls) == 1:
            raise VkError("longPoll", None, "ReadTimeout")
        bot.stop.set()

    monkeypatch.setattr(bot, "_step", step)
    bot._run()
    assert len(calls) == 2


def test_run_exits_immediately_when_stopped(monkeypatch):
    bot = VkBot(FakeStore())
    bot.stop.set()
    monkeypatch.setattr(bot, "_step", lambda: pytest.fail("не должен зваться"))
    bot._run()



def test_vendor_description_is_not_logged(caplog):
    bot = VkBot(FakeStore())
    bot._client.close()
    with httpx.Client(transport=httpx.MockTransport(lambda _: httpx.Response(
        200, json={"error": {"error_code": 7, "error_msg": "Permission to perform this action is denied"}},
    ))) as client, caplog.at_level(logging.ERROR):
        bot._client = client
        bot._send(42, "Расписание")
    assert "messages.send: 7" in caplog.text
    assert "Permission to perform this action" not in caplog.text


def test_room_card_warns_when_another_group_is_not_published():
    groups = [group("ИС-1", "is-1"), group("ИС-2", "is-2")]
    next_monday = MONDAY + dt.timedelta(days=7)
    saturday = MONDAY + dt.timedelta(days=5)
    schedule = {
        groups[0].id: {MONDAY: [Lesson(1, "Алгебра", room="305"), Lesson(2, "История", room="305")],
                       next_monday: [Lesson(1, "История", room="306")]},
        groups[1].id: {MONDAY: [Lesson(3, "История", room="305")]},
    }
    snap = make_snapshot(groups, schedule, [MONDAY, saturday, next_monday])
    now = dt.datetime.combine(MONDAY + dt.timedelta(days=6), dt.time(12), dt.UTC)
    summary, _, _ = rooms_overview(snap, now, next_monday, "1", None)
    card = room_text(snap, "Главный корпус", "305", next_monday, now.date(), None)
    assert "Свободные аудитории не подтверждены" in summary
    assert "Занятость может быть неполной" in card


@pytest.mark.parametrize("fail", ["connect", 429, 503])
def test_send_recovers_from_a_transient_failure(fail, monkeypatch):
    bot = VkBot(FakeStore())
    bot._client.close()
    monkeypatch.setattr(bot.stop, "wait", lambda _: False)
    seen = []

    def handler(request):
        seen.append(parse_qs(request.content.decode())["random_id"])
        if len(seen) == 1:
            if fail == "connect":
                raise httpx.ConnectTimeout("connect timed out", request=request)
            return httpx.Response(fail, json={})
        return httpx.Response(200, json={"response": 1})

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        bot._client = client
        bot._send(42, "Расписание")
    assert len(seen) == 2 and seen[0] == seen[1]


def test_shutdown_skips_remaining_events(monkeypatch):
    bot = VkBot(FakeStore())
    bot._client.close()
    bot._server, bot._key, bot._ts = "https://example.test/poll", "test", "1"
    seen = []

    def handle(event):
        seen.append(event)
        bot.stop.set()

    monkeypatch.setattr(bot, "_handle", handle)
    with httpx.Client(transport=httpx.MockTransport(
        lambda _: httpx.Response(200, json={"ts": "2", "updates": [{}, {}]}),
    )) as client:
        bot._client = client
        bot._long_poll()
    assert len(seen) == 1


def test_long_poll_pauses_when_key_is_rejected():
    bot = VkBot(FakeStore())
    bot._client.close()
    bot._server, bot._key, bot._ts = "https://example.test/poll", "test", "1"
    with httpx.Client(transport=httpx.MockTransport(
        lambda _: httpx.Response(200, json={"failed": 2}),
    )) as client:
        bot._client = client
        with pytest.raises(VkError):
            bot._long_poll()
    assert bot._ts is None


@pytest.mark.parametrize("current_rows", [[], [{"teacher": "Петров П.П.", "dates": "Уточнить"}]])
def test_expired_retake_sheet_hides_redirects(current_rows):
    payload = {"redirects": [{"teachers": ["Иванова И.И."], "to": "Петров П.П."}], "rows": [
        {"teacher": "Петров П.П.", "slots": [{"from": "2026-09-06", "to": "2026-09-06"}]},
    ] + current_rows}
    reply = retake_text(payload, MONDAY, None)
    assert ("Долги принимает" in reply) == bool(current_rows)
    assert ("Ближайшие пересдачи не указаны" in reply) == (not current_rows)


def test_teacher_retakes_include_exact_name_when_previous_payload_lacks_id():
    payload = {"rows": [
        {"teacher": "Вектор Вектор Векторович", "teacher_id": None, "room": "305",
         "slots": [{"from": "2026-09-07", "to": "2026-09-07"}]},
        {"teacher": "Вектор Вектор Васильевич", "teacher_id": None, "room": "306"},
    ]}
    reply = retake_text(payload, MONDAY, None, teacher_id="vector", teacher_name="Вектор Вектор Векторович")
    assert "305" in reply and "306" not in reply


def test_explicit_unread_sunday_is_not_a_day_off():
    sunday = MONDAY + dt.timedelta(days=6)
    g = group("ИС-1", "is-1")
    snap = make_snapshot([g], {g.id: {}}, [sunday], unread={g.id: {sunday: False}})
    assert "Не прочитан" in schedule_text(snap, g, GENERATED, sunday)


def test_rejected_subgroup_keeps_the_offer_and_does_not_open_another_group(monkeypatch):
    snapshot = make_snapshot([
        group("ИСП-924/1", "isp-924-1"), group("ИСП-924/2", "isp-924-2"),
        group("ИСП-905", "isp-905"), group("ЭК-905/3", "ek-905-3"),
        group("ЭК-924/2", "ek-924-2"),
    ], {}, [MONDAY])
    bot = VkBot(FakeStore(snapshot, GENERATED))
    sent = []
    monkeypatch.setattr(bot, "_send", lambda *args: sent.append(args[1]))

    def message(text):
        bot._handle({"type": "message_new", "object": {"message": {"from_id": 42, "text": text}}})
        return sent[-1]

    assert "несколько групп" in message("исп")
    assert "несколько групп" in message("924")
    assert "ЭК-905" not in message("/3")
    message("метка без совпадений")
    assert message("/2").startswith("ИСП-924/2\n")


def test_online_room_without_link_is_rendered():
    g = group("ИС-1", "is-1")
    snapshot = make_snapshot([g], {g.id: {MONDAY: [
        Lesson(1, "Алгебра", room="123", online=True),
    ]}}, [MONDAY])
    reply = schedule_text(snapshot, g, GENERATED, MONDAY)
    assert "онлайн" in reply and "123" in reply and "каб." not in reply


@pytest.mark.parametrize("view", ["today", "exams"])
def test_teacher_keeps_listed_lessons_on_partially_unread_day(view):
    payload = {"gn": "Кедрова Анна Ильинична", "kind": "teacher", "days": [{
        "d": MONDAY.isoformat(), "un": "missing", "ug": ["ИС-1"], "uk": ["ИС-3"],
        "l": [
            {"n": 2, "s": "Алгебра (экзамен)", "gr": "ИС-2"},
            {"n": 3, "s": "История (экзамен)", "gr": "ИС-3"},
        ],
    }]}
    now = dt.datetime.combine(MONDAY, dt.time(8), dt.UTC)
    reply = payload_text(payload, now, view, None)
    assert "Алгебра" in reply
    assert "История" in reply
    assert "Прежние пары: ИС-3" in reply
    assert "прочитан" in reply


def test_old_room_slot_does_not_open_a_different_slot():
    g = group("ИС-1", "is-1")
    snapshot = make_snapshot([g], {g.id: {MONDAY: [Lesson(1, "Алгебра", room="305")]}}, [MONDAY])
    reply, _, _ = rooms_overview(snapshot, GENERATED, MONDAY, "7", None)
    assert "нет в расписании звонков" in reply
    assert "1-я пара" not in reply
