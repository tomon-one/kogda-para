"""Уведомления сайта: подписки, служба целиком, API.

Шифрование — test_webpush.py, правила изменений и напоминаний —
test_push_changes.py, рассылка — test_push_delivery.py.
"""

import copy
import dataclasses
import datetime as dt

import pytest
from cryptography.hazmat.primitives.asymmetric import ec

from whensclass.push import changes, delivery, digest, service, subscription, webpush
from whensclass.push.webpush import b64encode

# --- подписки ------------------------------------------------------------------


@pytest.mark.parametrize("endpoint, ok", [
    ("https://web.push.apple.com/QGuQ/abc", True),
    ("https://fcm.googleapis.com/fcm/send/abc:APA91", True),
    ("https://updates.push.services.mozilla.com/wpush/v2/gAAA", True),
    ("https://wns2-db5p.notify.windows.com/w/?token=BQYAAA", True),
    ("http://web.push.apple.com/abc", False),
    ("https://web.push.apple.com:8443/abc", False),
    ("https://web.push.apple.com.evil.example/abc", False),
    ("https://user:pw@web.push.apple.com/abc", False),
    ("https://127.0.0.1/abc", False),
    ("https://localhost/abc", False),
    ("https://kogda-para-nsk.ru/v1/meta", False),
    ("https://web.push.apple.com/" + "a" * 1100, False),
    (None, False),
])
def test_only_browser_push_services(endpoint, ok):
    assert subscription.endpoint_allowed(endpoint) is ok


def _keys() -> dict:
    ua = ec.generate_private_key(ec.SECP256R1())
    return {
        "p256dh": b64encode(ua.public_key().public_bytes(
            webpush.Encoding.X962, webpush.PublicFormat.UncompressedPoint)),
        "auth": b64encode(b"0123456789abcdef"),
    }


def _body(**extra) -> dict:
    return {"endpoint": "https://web.push.apple.com/abc", "keys": _keys(),
            "kind": "group", "id": "isp-924-1", "changes": True, "remind": 20, **extra}


def test_subscription_parsed_and_checked():
    sub = subscription.parse_subscription(_body())
    assert sub["kind"] == "group" and sub["remind"] == 20 and sub["changes"] is True
    assert sub["digest"] == 0
    assert sub["extras"] == {}
    extras = {"isp-924-2": "ИСП-924/2"}
    assert subscription.parse_subscription(_body(extras=extras))["extras"] == extras
    # Сводка — минута дня по часам колледжа, 0 — выключена.
    assert subscription.parse_subscription(_body(digest=20 * 60))["digest"] == 1200
    assert subscription.parse_subscription(_body(digest=digest.DIGEST_MAX))["digest"] == 1439
    for bad in (
        _body(kind="room"), _body(id=""), _body(remind=5), _body(remind=241), _body(remind=True),
        _body(changes="да"), _body(keys={"p256dh": "AAAA", "auth": "AAAA"}),
        _body(endpoint="https://example.com/x"), [], "текст",
        _body(digest=5), _body(digest=digest.DIGEST_MIN - 1), _body(digest=1440),
        _body(digest=True), _body(digest="20:00"),
        _body(extras=[]), _body(extras={"isp-924-1": "Своя"}),
        _body(extras={"isp-924-2": ""}), _body(extras={str(i): "Группа" for i in range(6)}),
        _body(kind="teacher", extras=extras),
    ):
        with pytest.raises(subscription.BadSubscription):
            subscription.parse_subscription(bad)


def test_subscriptions_survive_restart_and_turn_off(tmp_path):
    push = service.Push(tmp_path, None)
    today = dt.date(2026, 9, 29)
    assert push.subscribe(subscription.parse_subscription(_body()), today)
    again = service.Push(tmp_path, None)
    assert again.count() == 1
    # Ни изменений, ни напоминаний — подписка стирается, а не висит пустой.
    assert again.subscribe(
        subscription.parse_subscription(_body(changes=False, remind=0)), today
    )
    assert service.Push(tmp_path, None).count() == 0


# --- служба целиком ------------------------------------------------------------------


class Recorder(service.Push):
    def __init__(self, path, vapid):
        super().__init__(path, vapid)
        self.sent = []
        # Днём: тихие часы проверяются отдельно.
        self.clock = lambda: dt.datetime(2026, 9, 8, 12, 0)

    def _dispatch(self, jobs):
        self.sent.extend(jobs)


def _vapid() -> webpush.Vapid:
    key = ec.generate_private_key(ec.SECP256R1())
    return webpush.Vapid(b64encode(key.private_numbers().private_value.to_bytes(32, "big")),
                         "https://kogda-para-nsk.ru")


@pytest.fixture
def snapshots(fixture_csv):
    from whensclass.domain.teachers import build_index
    from whensclass.parser.csv_schedule import FIXTURE
    from whensclass.parser.export import parse_csv

    before = parse_csv(fixture_csv, "расписание групп 01.-05.09", FIXTURE)
    after = parse_csv(fixture_csv, "расписание групп 01.-05.09", FIXTURE)
    day = dt.date(2026, 9, 8)
    lessons = after.schedule["isp-924-2"][day]
    first = lessons[0]
    lessons[0] = dataclasses.replace(first, cancelled=True)
    return before, build_index(before), after, build_index(after), day, first


def test_new_subscription_gets_a_hello_once(tmp_path):
    push = Recorder(tmp_path, _vapid())
    day = dt.date(2026, 9, 29)
    push.subscribe(subscription.parse_subscription(_body()), day)
    push.subscribe(subscription.parse_subscription(_body(remind=30)), day)
    assert [j.message["notification"]["data"]["t"] for j in push.sent] == ["hello"]
    note = push.sent[0].message["notification"]
    assert note["title"] == "Уведомления включены"
    assert note["body"] == (
        "Сюда будут приходить отмены и замены на сегодня и завтра и напоминания о паре."
    )
    # Декларативный формат Apple: нажатие ведёт на тот сайт, что подписан.
    assert push.sent[0].message["web_push"] == 8030 and push.sent[0].message["mutable"] is True
    assert note["navigate"] == "https://kogda-para-nsk.ru/"


def test_digest_only_subscription_hello_agrees_with_itself(tmp_path):
    """Подписка только со сводкой законна — и приветствие про одну сводку."""
    push = Recorder(tmp_path, _vapid())
    assert push.subscribe(
        subscription.parse_subscription(_body(changes=False, remind=0, digest=1200)),
        dt.date(2026, 9, 29),
    )
    assert push.sent[0].message["notification"]["body"] == (
        "Сюда будет приходить сводка о завтрашнем дне."
    )


def test_tested_site_is_opened_by_its_notifications(tmp_path):
    push = Recorder(tmp_path, _vapid())
    push.subscribe(subscription.parse_subscription(_body(site="tested")), dt.date(2026, 9, 29))
    assert push.sent[0].message["notification"]["navigate"] == "https://kogda-para-nsk.ru/tested/"
    with pytest.raises(subscription.BadSubscription):
        subscription.parse_subscription(_body(site="evil"))


def test_evening_digest_goes_once_at_its_minute(tmp_path, snapshots):
    _, _, after, at, day, _ = snapshots
    push = Recorder(tmp_path, _vapid())
    # Только сводка: ни изменений, ни напоминаний — подписка всё равно нужна.
    assert push.subscribe(subscription.parse_subscription(
        _body(id="isp-924-2", changes=False, remind=0, digest=20 * 60)), day)
    push.sent.clear()
    # Вечер накануне 8 сентября: сводка о завтрашнем дне.
    push.remind(after, at, now=dt.datetime(2026, 9, 7, 20, 0))
    digests = [j for j in push.sent if j.message["notification"]["data"]["t"] == "digest"]
    assert len(digests) == 1
    note = digests[0].message["notification"]
    assert note["title"].startswith("Завтра к ")
    assert note["data"]["day"] == "2026-09-08"
    assert digests[0].sub["endpoint"] == "https://web.push.apple.com/abc"
    # Та же минута и следующие — молча: отметка за завтрашний день.
    push.sent.clear()
    push.remind(after, at, now=dt.datetime(2026, 9, 7, 20, 1))
    assert not [j for j in push.sent if j.message["notification"]["data"]["t"] == "digest"]
    # Перезапуск службы отметку помнит.
    again = Recorder(tmp_path, _vapid())
    again.remind(after, at, now=dt.datetime(2026, 9, 7, 20, 5))
    assert not [j for j in again.sent if j.message["notification"]["data"]["t"] == "digest"]


def test_late_digest_after_midnight_uses_the_day_that_just_started(tmp_path, snapshots):
    before, bt, _, _, day, _ = snapshots
    push = Recorder(tmp_path, _vapid())
    push.subscribe(subscription.parse_subscription(
        _body(id="isp-924-2", changes=False, remind=0, digest=1439)), day)
    restarted = Recorder(tmp_path, _vapid())
    restarted.remind(before, bt, now=dt.datetime(2026, 9, 8, 0, 1))
    (job,) = restarted.sent
    note = job.message["notification"]
    assert note["title"].startswith("Сегодня к ")
    assert note["data"]["day"] == str(day)


def test_digest_not_queued_is_retried_after_restart(tmp_path, snapshots, monkeypatch):
    before, bt, _, _, day, _ = snapshots
    push = Recorder(tmp_path, _vapid())
    push.subscribe(subscription.parse_subscription(
        _body(id="isp-924-2", changes=False, remind=0, digest=1200)), day)
    due = dt.datetime(2026, 9, 7, 20, 0)

    def fail(jobs):
        raise RuntimeError("очередь недоступна")

    monkeypatch.setattr(push, "_dispatch", fail)
    with pytest.raises(RuntimeError):
        push.remind(before, bt, now=due)
    restarted = Recorder(tmp_path, _vapid())
    restarted.remind(before, bt, now=due + dt.timedelta(minutes=1))
    (job,) = restarted.sent
    assert job.message["notification"]["data"]["t"] == "digest"


@pytest.mark.parametrize("hour, minute", [(20, 0), (23, 59)])
def test_digest_retries_only_the_missed_recipient_without_restart(tmp_path, snapshots, monkeypatch, hour, minute):
    before, bt, _, _, day, _ = snapshots
    push = Recorder(tmp_path, _vapid())
    for endpoint in ("https://web.push.apple.com/abc", "https://web.push.apple.com/other"):
        push.subscribe(subscription.parse_subscription(
            _body(endpoint=endpoint, id="isp-924-2", changes=False, remind=0, digest=hour * 60 + minute)), day)
    push.sent.clear()
    due = dt.datetime(2026, 9, 7, hour, minute)
    dispatch = push._dispatch

    def fail_second(jobs):
        if push.sent:
            raise RuntimeError("очередь недоступна")
        dispatch(jobs)

    push.remind(before, bt, now=due - dt.timedelta(minutes=1))
    monkeypatch.setattr(push, "_dispatch", fail_second)
    with pytest.raises(RuntimeError):
        push.remind(before, bt, now=due)
    monkeypatch.setattr(push, "_dispatch", dispatch)
    push.remind(before, bt, now=due + dt.timedelta(minutes=2))
    assert [job.sub["endpoint"] for job in push.sent] == [
        "https://web.push.apple.com/abc", "https://web.push.apple.com/other",
    ]
    expected = "Сегодня к " if hour == 23 else "Завтра к "
    assert push.sent[1].message["notification"]["title"].startswith(expected)


def test_after_refresh_tells_only_subscribers_of_that_group(tmp_path, snapshots):
    before, bt, after, at, day, first = snapshots
    push = Recorder(tmp_path, _vapid())
    push.subscribe(subscription.parse_subscription(_body(id="isp-924-2")), day)
    push.subscribe(subscription.parse_subscription(
        _body(id="isp-924-1", endpoint="https://web.push.apple.com/other")), day)
    push.subscribe(subscription.parse_subscription(
        _body(id="isp-924-2", endpoint="https://web.push.apple.com/quiet", changes=False)), day)
    push.sent.clear()
    push.after_refresh(before, bt, after, at, day)
    assert len(push.sent) == 1
    job = push.sent[0]
    note = job.message["notification"]
    assert job.sub["endpoint"] == "https://web.push.apple.com/abc"
    assert note["data"]["t"] == "changes" and note["title"] == "Расписание изменилось"
    assert note["body"] == f"вт, 8 сентября: отменили {first.number} пару: {first.subject}"
    assert note["data"]["days"] == ["2026-09-08"]


def test_changes_at_night_wait_for_the_morning(tmp_path, snapshots):
    before, bt, after, at, day, first = snapshots
    push = Recorder(tmp_path, _vapid())
    push.subscribe(subscription.parse_subscription(_body(id="isp-924-2")), day)
    push.sent.clear()
    push.clock = lambda: dt.datetime(2026, 9, 7, 22, 30)
    push.after_refresh(before, bt, after, at, day)
    assert push.sent == []
    # Придержанное переживает перезапуск службы.
    again = Recorder(tmp_path, _vapid())
    again.remind(after, at, now=dt.datetime(2026, 9, 8, 6, 59))
    assert again.sent == []
    again.remind(after, at, now=dt.datetime(2026, 9, 8, 7, 0))
    changed = [j for j in again.sent if j.message["notification"]["data"]["t"] == "changes"]
    assert len(changed) == 1
    assert changed[0].message["notification"]["body"] == f"вт, 8 сентября: отменили {first.number} пару: {first.subject}"
    again.sent.clear()
    again.remind(after, at, now=dt.datetime(2026, 9, 8, 7, 1))
    assert not [j for j in again.sent if j.message["notification"]["data"]["t"] == "changes"]


def test_held_changes_go_out_by_day(tmp_path, snapshots):
    """Ночью правки нескольких заходов копятся по приходу; утром сегодня — первым:
    сервис-воркер оставляет первые восемь строк."""
    _, _, after, at, day, _ = snapshots
    push = Recorder(tmp_path, _vapid())
    push.subscribe(subscription.parse_subscription(_body(id="isp-924-2")), day)
    push.sent.clear()
    push._held = {("group", "isp-924-2"): [["2026-09-09", "ср: первая"], ["2026-09-08", "вт: вторая"],
                                           ["2026-09-09", "ср: третья"]]}
    push.remind(after, at, now=dt.datetime(2026, 9, 8, 7, 0))
    changed = [j for j in push.sent if j.message["notification"]["data"]["t"] == "changes"]
    assert changed[0].message["notification"]["body"] == "вт: вторая\nср: первая\nср: третья"
    # Больше восьми: уходят дальние дни, а в сегодняшнем — старые строки.
    many = [["2026-09-09", f"ср: {n}"] for n in range(4)] + [["2026-09-08", f"вт: {n}"] for n in range(7)]
    many.insert(5, ["2026-09-08", "вт: отменили"])
    many.append(["2026-09-08", "вт: вернули"])
    today = [x for x in many if x[0] == "2026-09-08"]
    assert len(today) == 9 and service._by_day(many) == today[1:]


def test_day_change_after_missed_morning_goes_after_the_night(tmp_path, snapshots):
    """Служба лежала в 7:00: первый заход днём шлёт ночное и свежее одним
    сообщением, свежее — последним."""
    before, bt, after, at, day, first = snapshots
    push = Recorder(tmp_path, _vapid())
    push.subscribe(subscription.parse_subscription(_body(id="isp-924-2")), day)
    push.sent.clear()
    push._held = {("group", "isp-924-2"): [["2026-09-08", "вт: ночная"]]}
    push.clock = lambda: dt.datetime(2026, 9, 8, 7, 30)
    push.after_refresh(before, bt, after, at, day)
    assert len(push.sent) == 1 and push._held == {}
    assert push.sent[0].message["notification"]["body"] == \
        f"вт: ночная\nвт, 8 сентября: отменили {first.number} пару: {first.subject}"


def test_held_changes_drop_past_days(tmp_path, snapshots):
    before, bt, after, at, day, _ = snapshots
    push = Recorder(tmp_path, _vapid())
    push.subscribe(subscription.parse_subscription(_body(id="isp-924-2")), day)
    push.sent.clear()
    push.clock = lambda: dt.datetime(2026, 9, 7, 23, 0)
    push.after_refresh(before, bt, after, at, day)
    # Утро после дня, о котором строки: сказать уже нечего.
    push.remind(after, at, now=dt.datetime(2026, 9, 9, 7, 0))
    assert not [j for j in push.sent if j.message["notification"]["data"]["t"] == "changes"]


def test_reminder_goes_once_at_its_minute(tmp_path, snapshots):
    _, _, after, at, day, _ = snapshots
    push = Recorder(tmp_path, _vapid())
    push.subscribe(subscription.parse_subscription(_body(id="isp-924-2", changes=False, remind=20)), day)
    push.sent.clear()
    payload = service._payload(after, at, ("group", "isp-924-2"), day)
    first = changes.reminders(payload, 20, day)[0]
    push.remind(after, at, now=first["at"] - dt.timedelta(minutes=1))
    assert push.sent == []
    push.remind(after, at, now=first["at"])
    push.remind(after, at, now=first["at"])
    assert len(push.sent) == 1
    job = push.sent[0]
    note = job.message["notification"]
    assert note["data"]["t"] == "lesson" and note["title"] == first["title"]
    assert job.ttl == 20 * 60
    # Позже начала пары повторять незачем.
    assert job.deadline == note["data"]["start"] / 1000


def _reminded(tmp_path, before, bt, day, changes_on=False):
    """Подписчик, которому уже ушло напоминание о первой паре; часы — до её конца."""
    push = Recorder(tmp_path, _vapid())
    push.subscribe(subscription.parse_subscription(
        _body(id="isp-924-2", changes=changes_on, remind=20)), day)
    first = changes.reminders(service._payload(before, bt, ("group", "isp-924-2"), day), 20, day)[0]
    push.remind(before, bt, now=first["at"])
    push.sent.clear()
    push.clock = lambda: first["start"] + dt.timedelta(minutes=10)
    return push, first


def test_reminder_of_cancelled_lesson_is_replaced_for_those_without_changes(tmp_path, snapshots):
    """Пару отменили после напоминания: у кого «изменения» выключены, на месте
    напоминания — «Пару отменили» (приложение своё тоже снимает)."""
    before, bt, after, at, day, _ = snapshots
    push, first = _reminded(tmp_path, before, bt, day)
    push.after_refresh(before, bt, after, at, day)
    assert len(push.sent) == 1
    note = push.sent[0].message["notification"]
    assert note["tag"] == "lesson" and note["title"] == f"Пару отменили — {first['subject']}"
    assert note["data"]["n"] == first["number"] and "start" not in note["data"]
    # С «изменениями» напоминание закрывает строка об отмене — второго не нужно.
    push, _ = _reminded(tmp_path / "c", before, bt, day, changes_on=True)
    push.after_refresh(before, bt, after, at, day)
    assert [j.message["notification"]["tag"] for j in push.sent] == ["changes"]


@pytest.mark.parametrize("changes_on", [False, True])
@pytest.mark.parametrize(("shift", "checked"), [(15, -10), (15, 5), (-15, -10)])
def test_reminder_is_rewritten_when_only_the_end_time_changes(
    tmp_path, snapshots, monkeypatch, changes_on, shift, checked,
):
    before, bt, _, _, day, _ = snapshots
    push, first = _reminded(tmp_path, before, bt, day, changes_on=changes_on)
    moved = copy.deepcopy(before)
    number = str(first["number"])
    new_end = first["end"] + dt.timedelta(minutes=shift)
    now = first["end"] + dt.timedelta(minutes=checked)
    push.clock = lambda: now
    moved.bells[day] = {number: (first["start"].strftime("%H:%M"), new_end.strftime("%H:%M"))}
    push.after_refresh(before, bt, moved, bt, day)
    (job,) = push.sent
    assert dt.datetime.fromtimestamp(job.message["notification"]["data"]["end"] / 1000, dt.UTC) == (
        new_end - dt.timedelta(hours=7)
    ).replace(tzinfo=dt.UTC)
    deadline = first["end"] if new_end <= now else new_end
    assert dt.datetime.fromtimestamp(job.deadline, dt.UTC) == (deadline - dt.timedelta(hours=7)).replace(tzinfo=dt.UTC)
    if new_end <= now:
        note = job.message["notification"]
        assert note["title"].startswith("Пара закончилась — ")
        assert "start" not in note["data"] and "join" not in note["data"]
    sent = []

    def send(_client, _vapid, _endpoint, _key, _auth, message, _ttl, **_options):
        sent.append(message)
        return webpush.Result(201)

    now_utc = (now - dt.timedelta(hours=7)).replace(tzinfo=dt.UTC)
    monkeypatch.setattr(delivery.time, "time", now_utc.timestamp)
    monkeypatch.setattr(webpush, "send", send)
    push._deliver(job, attempt=0)
    assert sent == [job.message]


def test_reminder_is_rewritten_when_room_changes_and_left_after_the_lesson(tmp_path, snapshots):
    before, bt, _, _, day, _ = snapshots
    from whensclass.domain.teachers import build_index

    moved = copy.deepcopy(before)
    lessons = moved.schedule["isp-924-2"][day]
    lessons[0] = dataclasses.replace(lessons[0], room="999")
    push, first = _reminded(tmp_path, before, bt, day)
    push.after_refresh(before, bt, moved, build_index(moved), day)
    assert len(push.sent) == 1
    note = push.sent[0].message["notification"]
    assert note["title"] == first["title"] and "999" in note["body"]
    # Пара кончилась — переписывать нечего.
    push.sent.clear()
    push.clock = lambda: first["end"] + dt.timedelta(minutes=1)
    push.after_refresh(before, bt, moved, build_index(moved), day)
    assert push.sent == []


def test_without_key_nothing_is_sent(tmp_path, snapshots):
    before, bt, after, at, day, _ = snapshots
    push = Recorder(tmp_path, None)
    push.subscribe(subscription.parse_subscription(_body(id="isp-924-2")), day)
    push.sent.clear()
    push.after_refresh(before, bt, after, at, day)
    assert push.sent == []


def test_missed_reminder_minute_is_caught_up_once(tmp_path, snapshots):
    """Выкладка в минуту напоминания его не теряет; догонялка после
    перезапуска не повторяет ушедшее — отметки на диске."""
    _, _, after, at, day, _ = snapshots
    push = Recorder(tmp_path, _vapid())
    push.subscribe(subscription.parse_subscription(_body(id="isp-924-2", changes=False, remind=20)), day)
    push.sent.clear()
    first = changes.reminders(service._payload(after, at, ("group", "isp-924-2"), day), 20, day)[0]
    push.remind(after, at, now=first["at"] + dt.timedelta(minutes=3))
    assert len(push.sent) == 1
    again = Recorder(tmp_path, push.vapid)
    again.remind(after, at, now=first["at"] + dt.timedelta(minutes=4))
    assert again.sent == []
    # После начала пары не догоняется.
    late = Recorder(tmp_path / "другой", push.vapid)
    late._subs = dict(push._subs)
    late.remind(after, at, now=first["start"] + dt.timedelta(minutes=1))
    assert late.sent == []


def test_freeze_stops_reminders_and_changes(tmp_path, snapshots, monkeypatch):
    """Заморозка — снимок заведомо чужой: напоминания по нему не шлются."""
    before, bt, after, at, day, _ = snapshots
    monkeypatch.setattr(service.settings, "freeze", True)
    push = Recorder(tmp_path, _vapid())
    push.subscribe(subscription.parse_subscription(_body(id="isp-924-2", remind=20)), day)
    push.sent.clear()
    first = changes.reminders(service._payload(after, at, ("group", "isp-924-2"), day), 20, day)[0]
    push.remind(after, at, now=first["at"])
    push.after_refresh(before, bt, after, at, day)
    assert push.sent == []


def test_one_failing_subject_does_not_silence_the_rest(tmp_path, snapshots, monkeypatch):
    """Сбой подсчёта у одной группы не роняет сводку остальным."""
    before, bt, after, at, day, _first = snapshots
    push = Recorder(tmp_path, _vapid())
    push.subscribe(subscription.parse_subscription(_body(id="isp-924-2")), day)
    push.subscribe(subscription.parse_subscription(
        _body(id="isp-924-1", endpoint="https://web.push.apple.com/other")), day)
    push.sent.clear()
    real = changes.change_lines

    def flaky(old, new, today, same=False):
        if new.get("g") == "isp-924-1":
            raise ValueError("Invalid IPv6 URL")
        return real(old, new, today)

    monkeypatch.setattr(changes, "change_lines", flaky)
    push.after_refresh(before, bt, after, at, day)
    assert [j.sub["id"] for j in push.sent] == ["isp-924-2"]


def test_gone_group_gets_one_notice_then_is_dropped(tmp_path, snapshots, monkeypatch):
    """Группу переименовали: через час — «выберите заново», через две недели —
    запись стёрта; вернулась группа — всё как было."""
    _, _, after, at, day, _ = snapshots
    push = Recorder(tmp_path, _vapid())
    push.subscribe(subscription.parse_subscription(_body(id="isp-924-9", remind=20)), day)
    push.sent.clear()
    clock = [1000.0]
    monkeypatch.setattr(service.time, "monotonic", lambda: clock[0])
    push._checked = -1e9
    push._check(after, at, day, fresh=True)
    assert push.sent == []
    clock[0] += service.GONE_NOTICE_AFTER + service.CHECK_EVERY
    push._check(after, at, day, fresh=True)
    assert [j.message["notification"]["title"] for j in push.sent] == ["Группы больше нет в таблице"]
    # Служба уже ждала час — страница не ждёт своего (main.js, ?gone=1).
    note = push.sent[0].message["notification"]
    assert note["navigate"].endswith("/?gone=1&who=group%3Aisp-924-9")
    assert note["data"]["who"] == "group:isp-924-9"
    clock[0] += service.CHECK_EVERY
    push._check(after, at, day, fresh=True)
    assert len(push.sent) == 1, "одно уведомление, не каждые десять минут"
    # Страница пересылает подписку раз в сутки — отметка о пропаже остаётся,
    # и «выберите заново» не приходит снова.
    push.subscribe(subscription.parse_subscription(_body(id="isp-924-9", remind=20)), day)
    clock[0] += service.CHECK_EVERY
    push._check(after, at, day, fresh=True)
    assert len(push.sent) == 1, "пересылка не повторяет «выберите заново»"
    clock[0] += service.CHECK_EVERY
    push._check(after, at, day + dt.timedelta(days=service.GONE_DROP_DAYS), fresh=True)
    assert push.count() == 0


def test_missing_extras_are_reported_together_and_again_only_after_return(tmp_path, snapshots, monkeypatch):
    _, _, full, teachers, day, _ = snapshots
    extra_group = next(g for g in full.groups if g.id == "isp-924-2")
    primary, other = [g for g in full.groups if g.id != extra_group.id][:2]
    extras = {extra_group.id: extra_group.name, other.id: other.name}
    missing = dataclasses.replace(full, groups=[g for g in full.groups if g.id not in extras])
    sub = subscription.parse_subscription(_body(id=primary.id, extras=extras, site="tested"))
    push = Recorder(tmp_path, _vapid())
    push.subscribe(sub, day)
    push.sent.clear()

    clock = [1000.0]
    monkeypatch.setattr(service.time, "monotonic", lambda: clock[0])
    push._check_gone(missing, teachers, day)
    clock[0] += service.GONE_NOTICE_AFTER - 1
    push._check_gone(missing, teachers, day)
    assert not push.sent
    clock[0] += 1
    push._check_gone(missing, teachers, day)
    [job] = push.sent
    note = job.message["notification"]
    assert note["tag"] == "extras-gone"
    assert note["navigate"].endswith("/tested/")
    assert all(name in note["title"] for name in extras.values())

    # Перезапуск и обновление подписки сохраняют отметку. Даже через две
    # недели пропажа дополнительных групп не отключает подписку на свою.
    push = Recorder(tmp_path, _vapid())
    push.subscribe(sub, day)
    push._check_gone(missing, teachers, day)
    clock[0] += service.GONE_NOTICE_AFTER
    push._check_gone(missing, teachers, day + dt.timedelta(days=15))
    assert not push.sent
    assert push.count() == 1

    push.subscribe({**sub, "extras": {extra_group.id: extra_group.name}}, day)
    push._check_gone(full, teachers, day)
    push._check_gone(missing, teachers, day)
    clock[0] += service.GONE_NOTICE_AFTER
    push._check_gone(missing, teachers, day)
    [job] = push.sent
    assert job.message["notification"]["title"] == f"Группы {extra_group.name} сейчас нет в таблице"


def test_existing_subscription_accepts_extra_edits_when_primary_is_missing(tmp_path):
    push = Recorder(tmp_path, None)
    day = dt.date(2026, 9, 8)
    sub = subscription.parse_subscription(_body(extras={"isp-924-2": "ИСП-924/2"}))
    assert push.subscribe(sub, day, known=False) is None
    assert push.subscribe(sub, day)
    assert push.subscribe({**sub, "extras": {}}, day, known=False)
    assert push._snapshot_subs()[0]["extras"] == {}


def test_teacher_without_lessons_now_still_gets_changes(tmp_path, snapshots):
    """У почасовика пару отдали замене — в новом снимке его нет, но он был в
    прежних: и приложение, и сайт говорят «убрали»."""
    _before, bt, after, _at, day, _ = snapshots
    tid = next(iter(bt.names))
    known = {tid: bt.names[tid]}
    for by_date in after.schedule.values():
        for d, lessons in by_date.items():
            by_date[d] = [dataclasses.replace(x, teachers=tuple(t for t in x.teachers
                                                                  if t != bt.names[tid]))
                          for x in lessons]
    from whensclass.domain.teachers import build_index

    after_index = build_index(after)
    assert tid not in after_index.names
    new = service._payload(after, after_index, ("teacher", tid), day, known.get)
    assert new is not None and all(not d["l"] for d in new["days"])


def test_teacher_subscription_follows_a_corrected_spelling(tmp_path, snapshots):
    """Колледж исправил опечатку в имени в том же обновлении, где отменил
    пару: подписка по прежнему id получает отмену, хотя ответ пришёл под
    другим id."""
    before, bt, after, _at, day, first = snapshots
    name = first.teachers[0]
    fixed = name[:-1] + ("а" if name[-1] != "а" else "о")
    for by_date in after.schedule.values():
        for d, lessons in by_date.items():
            by_date[d] = [dataclasses.replace(x, teachers=tuple(fixed if t == name else t for t in x.teachers))
                          for x in lessons]
    from whensclass.domain.teachers import build_index

    tid = next(t for t, n in bt.names.items() if n == name)
    push = Recorder(tmp_path, _vapid())
    push.known_teacher = {tid: name}.get
    push.subscribe(subscription.parse_subscription(_body(kind="teacher", id=tid)), day)
    push.sent.clear()
    push.after_refresh(before, bt, after, build_index(after), day)
    assert [j.message["notification"]["data"]["t"] for j in push.sent] == ["changes"]
    assert f"отменили {first.number} пару" in push.sent[0].message["notification"]["body"]


def test_shift_of_two_neighbours_is_not_sent_to_them(tmp_path, snapshots, monkeypatch):
    """Сдвиг у двух соседних групп отказом не ловится (порог — три): им —
    ничего, а не уведомление с парами соседа, владельцу — тревога; остальным
    — как обычно."""
    before, bt, _after, _at, day, _first = snapshots
    import copy

    shifted = copy.deepcopy(before)
    order = []
    for g in shifted.groups:
        if g.id not in order:
            order.append(g.id)
    a, b, c = order[1], order[2], order[3]
    shifted.schedule[b][day] = list(before.schedule[a][day])
    shifted.schedule[c][day] = list(before.schedule[b][day])
    said = []
    monkeypatch.setattr(service.alerts, "notify", lambda kind, text, **k: said.append(kind))
    push = Recorder(tmp_path, _vapid())
    for gid in (b, c):
        push.subscribe(subscription.parse_subscription(
            _body(id=gid, endpoint=f"https://web.push.apple.com/{gid}")), day)
    push.sent.clear()
    from whensclass.domain.teachers import build_index

    push.after_refresh(before, bt, shifted, build_index(shifted), day)
    assert push.sent == [] and said == ["push-shift"]


def test_future_neighbour_shift_outside_push_window_is_silent(tmp_path, snapshots, monkeypatch):
    before, bt, _after, _at, day, _first = snapshots
    import copy

    shifted = copy.deepcopy(before)
    a, b, c = list(dict.fromkeys(g.id for g in shifted.groups))[1:4]
    future = day + dt.timedelta(days=2)
    if future not in before.dates:
        before.dates.append(future)
        shifted.dates.append(future)
    for gid in (a, b, c):
        before.schedule[gid][future] = list(before.schedule[gid][day])
        shifted.schedule[gid][future] = list(before.schedule[gid][day])
    shifted.schedule[b][future] = list(before.schedule[a][future])
    shifted.schedule[c][future] = list(before.schedule[b][future])

    from whensclass.parser.shift import neighbour_runs
    assert {b, c} <= neighbour_runs(shifted, before, day)
    said = []
    monkeypatch.setattr(service.alerts, "notify", lambda kind, text, **k: said.append(kind))
    push = Recorder(tmp_path, _vapid())
    push.subscribe(subscription.parse_subscription(_body(id=b)), day)
    push.sent.clear()
    push.after_refresh(before, bt, shifted, bt, day)
    assert push.sent == [] and said == []


def test_vertical_shift_of_a_column_is_not_sent_to_it(tmp_path, snapshots, monkeypatch):
    """Пары колонки съехали по вертикали (номера под вопросом), а лист принят:
    её подписчикам — ничего, владельцу — тревога (vertical_groups в _suspects)."""
    before, bt, _after, _at, day, _first = snapshots
    import copy

    gid = "isp-924-2"
    shifted = copy.deepcopy(before)
    for d, lessons in before.schedule[gid].items():
        shifted.schedule[gid][d] = [dataclasses.replace(x, number=x.number + 1) for x in lessons]
    said = []
    monkeypatch.setattr(service.alerts, "notify", lambda kind, text, **k: said.append(kind))
    push = Recorder(tmp_path, _vapid())
    push.subscribe(subscription.parse_subscription(_body(id=gid)), day)
    push.sent.clear()
    from whensclass.domain.teachers import build_index

    push.after_refresh(before, bt, shifted, build_index(shifted), day)
    assert push.sent == [] and said == ["push-shift"]
