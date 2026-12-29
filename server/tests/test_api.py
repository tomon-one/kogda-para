"""Поведение API: условные запросы, отсутствующие данные, границы дат."""

import datetime as dt
import gzip
import json
import random

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from whensclass.api.routes import router
from whensclass.domain.models import SheetPlace
from whensclass.parser.csv_schedule import FIXTURE
from whensclass.parser.export import parse_csv


class FakeStore:
    def __init__(self, snapshot, known=None):
        from whensclass.domain.teachers import build_index

        self.snapshot = snapshot
        self.teachers = build_index(snapshot) if snapshot is not None else None
        self.generated = dt.datetime(2026, 9, 7, 3, 32, 11, tzinfo=dt.UTC)
        self.known = known or {}

    def known_teacher(self, teacher_id):
        return self.known.get(teacher_id)

    def read_view(self, include_teachers=False):
        return self.snapshot, self.generated, self.teachers if include_teachers else None


class FakeRefresher:
    status = "ok"
    checked_at = dt.datetime(2026, 9, 7, 3, 32, 11, tzinfo=dt.UTC)
    failing_since = None
    last_error = None

    def editing(self):
        return False


@pytest.fixture(autouse=True)
def today_inside_the_fixture(monkeypatch):
    """Фикстура покрывает 02.09–12.09; «сегодня» для /healthz — вторник внутри."""
    from whensclass.api import routes
    from whensclass.storage import snapshot_store

    monkeypatch.setattr(routes, "_today", lambda: dt.date(2026, 9, 8))
    monkeypatch.setattr(snapshot_store, "_today", routes._today)


@pytest.fixture(scope="module")
def client(fixture_csv):
    snapshot = parse_csv(fixture_csv, "расписание групп 01.-05.09", FIXTURE)
    # Строки дней служба берёт из Sheets API; здесь они выдуманы, но лист тот.
    snapshot.places = {
        day: SheetPlace(gid="656498718", row=6 + 12 * i) for i, day in enumerate(snapshot.dates)
    }
    app = FastAPI()
    app.include_router(router)
    app.state.store = FakeStore(snapshot)
    app.state.refresher = FakeRefresher()
    return TestClient(app)


def test_schedule_points_into_the_sheet(client):
    """Ссылка «открыть таблицу» ведёт на лист, а колонка и строка — к ячейке."""
    body = client.get("/v1/schedule/isp-924-2?from=2026-09-07&days=3").json()
    assert body["src_url"].endswith("#gid=656498718")
    assert body["col"] == "S"
    assert all(isinstance(day["row"], int) and day["row"] > 1 for day in body["days"])


def test_meta_points_at_the_sheet_of_today(client, monkeypatch):
    from whensclass.api import routes

    # Воскресенье 13.09 в фикстуру не попадает — берётся ближайший день, с того
    # же листа: так проверяется запасной поиск ближайшего.
    monkeypatch.setattr(routes, "_today", lambda: dt.date(2026, 9, 13))
    body = client.get("/v1/meta").json()
    assert body["src_url"].endswith("#gid=656498718")


def test_groups(client):
    response = client.get("/v1/groups")
    assert response.status_code == 200
    ids = [g["id"] for g in response.json()["groups"]]
    assert "isp-924-2" in ids


@pytest.mark.parametrize("version", ["v1", "v2"])
def test_teacher_during_publication(client, version):
    old = client.app.state.store
    tid = next(iter(old.teachers.names))
    path = f"/{version}/teacher/{tid}"
    expected = client.get(path)
    assert expected.status_code == 200

    class SwitchingStore:
        # Сразу после получения снимка публикуется пустой индекс.
        current = old
        known_teacher = old.known_teacher

        def read_view(self, include_teachers=False):
            view = self.current.read_view(include_teachers)
            self.current = FakeStore(None)
            return view

        @property
        def snapshot(self):
            return self.read_view()[0]

        def __getattr__(self, name):
            return getattr(self.current, name)

    app = FastAPI()
    app.include_router(router)
    app.state.store = SwitchingStore()
    with TestClient(app) as changing:
        assert changing.get(path).json() == expected.json()
        assert changing.get(path).status_code == 503


def test_schedule(client):
    response = client.get("/v1/schedule/isp-924-2", params={"from": "2026-09-07"})
    assert response.status_code == 200
    body = response.json()
    assert body["gn"] == "ИСП-924/2"
    assert [d["d"] for d in body["days"]] == ["2026-09-07", "2026-09-08", "2026-09-09"]


def test_unchanged_answer_is_not_sent_twice(client):
    """Второй запрос с тем же ETag должен получить 304 и пустое тело."""
    first = client.get("/v1/schedule/isp-924-2", params={"from": "2026-09-07"})
    tag = first.headers["etag"]
    again = client.get(
        "/v1/schedule/isp-924-2",
        params={"from": "2026-09-07"},
        headers={"If-None-Match": tag},
    )
    assert again.status_code == 304
    assert not again.content


def test_unknown_group_is_404(client):
    assert client.get("/v1/schedule/нет-такой").status_code == 404


def test_days_limit_is_enforced(client):
    assert client.get("/v1/schedule/isp-924-2", params={"days": 99}).status_code == 422


def test_meta_and_health(client):
    meta = client.get("/v1/meta").json()
    assert meta["status"] == "ok"
    assert meta["cov"] == ["2026-09-02", "2026-09-12"]
    assert client.get("/healthz").status_code == 200


def test_health_reports_known_gaps_without_hiding_other_unread_days(fixture_csv, monkeypatch):
    from whensclass.config import settings

    monkeypatch.setattr(settings, "quiet_groups", ("isp-924-2",))
    today = dt.date(2026, 9, 8)
    tomorrow = today + dt.timedelta(days=1)
    snapshot = parse_csv(fixture_csv, "расписание групп 01.-05.09", FIXTURE)
    snapshot.unread = {
        "isp-924-2": {today: True},
        "bp-1126": {today - dt.timedelta(days=1): True},
    }
    app = FastAPI()
    app.include_router(router)
    app.state.store = FakeStore(snapshot)
    app.state.refresher = FakeRefresher()
    client = TestClient(app)

    health = client.get("/healthz")
    assert health.status_code == client.head("/healthz").status_code == 200
    assert health.json() == {
        "ok": True, "status": "ok",
        "note": "не прочитаны дни известных групп: 08.09: ИСП-924/2",
    }
    meta = client.get("/v1/meta").json()
    assert (meta["status"], meta["refresh"]) == ("stale", "ok")
    schedule = client.get("/v1/schedule/isp-924-2?from=2026-09-08&days=1&marks=1").json()
    assert schedule["days"][0]["un"] == "kept"

    snapshot.unread["bp-1126"][tomorrow] = False
    health = client.get("/healthz")
    assert health.status_code == 503
    assert health.json() == {
        "ok": False, "status": "stale", "reason": "не прочитаны дни: 09.09: БП-1126",
    }
    app.state.refresher.status = "stale"
    assert client.get("/healthz").json()["reason"] == "не обновляется: stale"


def test_health_is_503_when_stale_or_today_is_uncovered(fixture_csv, monkeypatch):
    """/healthz отвечает по существу: stale и непокрытый учебный день — 503."""
    from whensclass.api import routes

    snapshot = parse_csv(fixture_csv, "расписание групп 01.-05.09", FIXTURE)
    app = FastAPI()
    app.include_router(router)
    app.state.store = FakeStore(snapshot)
    refresher = FakeRefresher()
    app.state.refresher = refresher
    client = TestClient(app)

    refresher.status = "stale"
    refresher.last_error = "формат таблицы изменился: повторный заголовок"
    refresher.failing_since = dt.datetime(2026, 9, 11, 4, 0, tzinfo=dt.UTC)
    response = client.get("/healthz")
    assert response.status_code == 503
    assert "повторный заголовок" in response.json()["reason"]
    meta = client.get("/v1/meta").json()
    assert meta["since"] == "2026-09-11T04:00:00Z"
    assert meta["err"].startswith("формат таблицы")

    refresher.status = "ok"
    refresher.last_error = refresher.failing_since = None
    assert "since" not in client.get("/v1/meta").json()
    # Сторожки ходят и HEAD-ом: код ответа тот же.
    assert client.head("/healthz").status_code == 200
    # Понедельник за краем листа — 503; воскресенье за краем — норма.
    monkeypatch.setattr(routes, "_today", lambda: dt.date(2026, 9, 14))
    assert client.get("/healthz").status_code == 503
    monkeypatch.setattr(routes, "_today", lambda: dt.date(2026, 9, 13))
    assert client.get("/healthz").status_code == 200
    # Лист кончился больше недели назад — каникулы: 200 с пометкой, а не 503
    # все учебные дни лета.
    monkeypatch.setattr(routes, "_today", lambda: dt.date(2026, 9, 21))
    holiday = client.get("/healthz")
    assert holiday.status_code == 200 and "каникулы" in holiday.json()["note"]


def test_empty_store_answers_503(fixture_csv):
    """Пока таблица не разобрана, сервис честно говорит, что данных нет."""
    app = FastAPI()
    app.include_router(router)
    app.state.store = FakeStore(None)
    app.state.refresher = FakeRefresher()
    client = TestClient(app)
    assert client.get("/v1/meta").status_code == 503
    assert client.get("/healthz").status_code == 503


def test_user_agent_is_ascii():
    """Заголовки HTTP кириллицу не переносят — живой запрос с ней падает."""
    from whensclass.config import settings

    settings.user_agent.encode("latin-1")


def test_release_url_is_https(client, monkeypatch):
    """Ссылка на сборку уходит наружу и живёт в чатах: только https.

    Служба не верит заголовкам от nginx (иначе в журнал попадал бы адрес
    телефона), поэтому сама она видит http.
    """
    from whensclass.api import routes

    monkeypatch.setattr(routes, "latest_release", lambda _, channel="main": {
        "versionCode": 1,
        "versionName": "b-Тест.0.0.1",
        "file": "kogda-para-1.apk",
    })
    body = client.get("/v1/app").json()
    assert body["url"].startswith("https://"), body["url"]
    assert body["url"].endswith("/download/kogda-para-1.apk")


def test_tested_channel_has_its_own_release(client, monkeypatch):
    """Tested-сборка спрашивает свой канал; основное приложение его не видит."""
    from whensclass.api import routes

    asked = []

    def fake(_, channel="main"):
        asked.append(channel)
        return {"versionCode": 401 if channel == "tested" else 4,
                "versionName": "pr-Зерно.0.1.3", "file": f"kogda-para-{channel}.apk"}

    monkeypatch.setattr(routes, "latest_release", fake)
    assert client.get("/v1/app").json()["versionCode"] == 4
    assert client.get("/v1/app?channel=tested").json()["versionCode"] == 401
    assert client.get("/v1/app?channel=beta").status_code == 404
    assert asked == ["main", "tested"]


def test_seen_teacher_expires_with_no_new_snapshot(tmp_path, monkeypatch):
    from whensclass.storage import snapshot_store

    (tmp_path / "teachers_seen.json").write_text(json.dumps({
        "a": {"name": "Имя", "seen": "2026-09-08"},
        "b": {"name": "Другое имя", "seen": "не дата"},
    }))
    store = snapshot_store.SnapshotStore(tmp_path)
    today = dt.date(2026, 9, 8) + dt.timedelta(days=60)
    monkeypatch.setattr(snapshot_store, "_today", lambda: today)
    assert store.known_teacher("a") == "Имя"
    assert store.known_teacher("b") is None
    today += dt.timedelta(days=1)
    assert store.known_teacher("a") is None


def test_teacher_without_lessons_this_sheet_is_not_gone(tmp_path, fixture_csv):
    """Преподаватель, у которого в новом листе нет пар, — «пар нет», а не 404 и
    «вас больше нет в таблице»."""
    import dataclasses

    from whensclass.storage.snapshot_store import SnapshotStore

    store = SnapshotStore(tmp_path)
    before = parse_csv(fixture_csv, "лист", FIXTURE)
    store.put(before, dt.datetime(2026, 9, 7, tzinfo=dt.UTC))
    tid, name = next(iter(store.teachers.names.items()))
    after = parse_csv(fixture_csv, "лист", FIXTURE)
    after.schedule = {
        gid: {day: [dataclasses.replace(x, teachers=tuple(t for t in x.teachers if t != name))
                    for x in lessons] for day, lessons in by_date.items()}
        for gid, by_date in after.schedule.items()
    }
    store.put(after, dt.datetime(2026, 9, 8, tzinfo=dt.UTC))
    assert tid not in store.teachers.names

    app = FastAPI()
    app.include_router(router)
    app.state.store = store
    app.state.refresher = FakeRefresher()
    client = TestClient(app)
    response = client.get(f"/v1/teacher/{tid}?from=2026-09-07&days=3")
    assert response.status_code == 200
    assert response.json()["gn"] == name
    assert all(day["l"] == [] for day in response.json()["days"])
    assert client.get("/v1/teacher/nikogda-ne-bylo?from=2026-09-07").status_code == 404


def test_schedule_is_revalidated_every_time(client):
    """Хранить можно, отдавать без сверки ETag — нет: с max-age телефон отдаёт
    кэш как свежий."""
    response = client.get("/v1/schedule/isp-924-2?from=2026-09-07&days=3")
    assert "no-cache" in response.headers["cache-control"]
    assert "max-age" not in response.headers["cache-control"]


def test_autodocs_are_not_served():
    """/docs и /openapi.json наружу не отдаются — службе они ни к чему."""
    from whensclass.main import app as real_app

    client = TestClient(real_app)  # без with: служба не стартует, нужны только маршруты
    assert client.get("/docs").status_code == 404
    assert client.get("/openapi.json").status_code == 404


def test_watchdogs_may_use_head(client):
    """nginx пропускает HEAD — служба отвечает на него, а не 405."""
    assert client.head("/v1/meta").status_code == 200
    assert client.head("/v1/schedule/isp-924-2?from=2026-09-07&days=3").status_code == 200


def test_known_teacher_without_lessons_gets_free_days_but_fixed_typo_gets_404(fixture_csv):
    """Знакомый преподаватель без пар в листе (отпуск) — «пар нет», не 404.
    Но если колледж исправил опечатку в его имени и тот же человек с парами
    стоит под другим id, пустые дни 60 дней говорили бы «пар нет»: тогда 404,
    и приложение предложит выбрать заново."""
    snapshot = parse_csv(fixture_csv, "расписание групп 01.-05.09", FIXTURE)
    app = FastAPI()
    app.include_router(router)
    store = FakeStore(snapshot)
    real = next(iter(store.teachers.names.values()))
    surname, *rest = real.split()
    typo = " ".join([surname, *(w[0] + "ъ" + w[1:] for w in rest)])
    store.known = {"otpusk-o-o": "Отпусков Олег Олегович", "typo-id": typo}
    app.state.store = store
    app.state.refresher = FakeRefresher()
    client = TestClient(app)

    away = client.get("/v1/teacher/otpusk-o-o?from=2026-09-07&days=3")
    assert away.status_code == 200
    assert all(day["l"] == [] for day in away.json()["days"])
    assert client.get("/v1/teacher/typo-id?from=2026-09-07&days=3").status_code == 404


def test_health_is_503_when_today_is_only_a_skeleton(fixture_csv):
    """Дата сегодня в листе есть (каркас вписан
    заранее), а пар почти ни у кого — это не «здоров», хотя статус ok."""
    snapshot = parse_csv(fixture_csv, "расписание групп 01.-05.09", FIXTURE)
    today = dt.date(2026, 9, 8)
    keep = snapshot.groups[0].id
    for gid, by_date in snapshot.schedule.items():
        if gid != keep:
            by_date.pop(today, None)
    app = FastAPI()
    app.include_router(router)
    app.state.store = FakeStore(snapshot)
    app.state.refresher = FakeRefresher()
    response = TestClient(app).get("/healthz")
    assert response.status_code == 503
    assert "не дописан" in response.json()["reason"]


def test_cancelled_lesson_carries_x_and_c(client, fixture_csv):
    """Признаки отмены и причины в JSON: без них отменённые пары у всех придут
    как обычные."""
    snapshot = parse_csv(fixture_csv, "расписание групп 01.-05.09", FIXTURE)
    gid, day, lesson = next(
        (gid, day, x)
        for gid, by_date in snapshot.schedule.items()
        for day, lessons in by_date.items()
        for x in lessons
        if x.cancelled and x.note
    )
    body = client.get(f"/v1/schedule/{gid}?from={day}&days=1").json()
    [sent] = [x for x in body["days"][0]["l"] if x["n"] == lesson.number and x.get("x")]
    assert sent["x"] == 1 and sent["c"] == lesson.note


def test_routes_cut_the_unpublished_tail_by_today(monkeypatch):
    """Маршруты передают today: без него недописанная неделя снова выйдет «пар
    нет», а не «ещё не опубликовано»."""
    from whensclass.api import routes
    from whensclass.domain.models import GroupRef, Lesson, Snapshot

    week = [dt.date(2026, 9, 21) + dt.timedelta(days=d) for d in range(6)]
    nxt = [d + dt.timedelta(days=7) for d in week]
    refs = [GroupRef(name=f"Г-{n}", id=f"g-{n}", column=2 + 4 * n) for n in range(4)]
    snap = Snapshot(sheet_title="лист", groups=refs, dates=week + nxt)
    lesson = Lesson(number=1, subject="Физика", teachers=("Ковач Т.",))
    for n, ref in enumerate(refs):
        snap.schedule[ref.id] = {d: [lesson] for d in week + (nxt if n == 0 else [])}
    monkeypatch.setattr(routes, "_today", lambda: dt.date(2026, 9, 24))
    app = FastAPI()
    app.include_router(router)
    app.state.store = FakeStore(snap)
    app.state.refresher = FakeRefresher()
    client = TestClient(app)
    body = client.get("/v1/schedule/g-2?from=2026-09-21&days=13").json()
    assert body["cov"] == ["2026-09-21", "2026-09-26"]
    teacher = client.get("/v1/teacher/kovach-t?from=2026-09-21&days=13").json()
    assert teacher["cov"] == ["2026-09-21", "2026-09-26"]


@pytest.mark.parametrize("broken", ["{обрыв записи", "[]"])
def test_broken_snapshot_on_disk_falls_back_to_the_previous(tmp_path, fixture_csv, broken):
    """Испорчен основной снимок — поднимается прежний, snapshot.prev.json."""
    from whensclass.storage.snapshot_store import SnapshotStore

    store = SnapshotStore(tmp_path)
    snapshot = parse_csv(fixture_csv, "лист", FIXTURE)
    generated = dt.datetime(2026, 9, 7, 3, 32, tzinfo=dt.UTC)
    store.put(snapshot, generated)
    store.put(snapshot, generated + dt.timedelta(minutes=20))
    (tmp_path / "snapshot.json").write_text(broken, "utf-8")
    again = SnapshotStore(tmp_path)
    assert again.load() is True and again.generated == generated


def test_failed_write_after_fallback_keeps_the_previous_snapshot(tmp_path, fixture_csv):
    from whensclass.storage import snapshot_store

    store = snapshot_store.SnapshotStore(tmp_path)
    snapshot = parse_csv(fixture_csv, "лист", FIXTURE)
    first = dt.datetime(2026, 9, 7, tzinfo=dt.UTC)
    store.put(snapshot, first)
    store.put(snapshot, first + dt.timedelta(minutes=20))
    store.path.write_text("{", "utf-8")
    restarted = snapshot_store.SnapshotStore(tmp_path)
    assert restarted.load()

    # Запись во временный файл проходит, замена каталога файлом — нет.
    restarted.path.rename(tmp_path / "broken")
    restarted.path.mkdir()
    with pytest.raises(OSError):
        restarted.put(snapshot, first + dt.timedelta(minutes=40))
    assert restarted.generated == first
    assert not list(tmp_path.glob(".tmp*"))
    again = snapshot_store.SnapshotStore(tmp_path)
    assert again.load() and again.generated == first


def test_build_below_the_minimum_is_told_to_update(client, monkeypatch):
    """Сборка ниже min_build — 426 на расписание; /v1/app отвечает, по нему и
    обновляются; без заголовка (прежние сборки, сайт) — как всегда."""
    from whensclass.api import routes
    from whensclass.config import settings

    monkeypatch.setattr(routes, "latest_release", lambda _, channel="main": {
        "versionCode": 9, "versionName": "r-Тест.1.2.0", "file": "kogda-para-9.apk"})
    monkeypatch.setattr(settings, "min_build", 8)
    old, new = {"X-App-Build": "7"}, {"X-App-Build": "8"}
    for path in ("/v1/meta", "/v1/groups", "/v1/teachers", "/v1/schedule/isp-924-2"):
        answer = client.get(path, headers=old)
        assert answer.status_code == 426 and answer.json()["min"] == 8, path
        assert client.get(path, headers=new).status_code == 200, path
        assert client.get(path).status_code == 200, path
    assert client.get("/v1/app", headers=old).json()["versionCode"] == 9
    # «²» — цифра для isdigit, но не для int(): не 500, а как без заголовка.
    assert client.get("/v1/meta", headers={"X-App-Build": b"\xb2"}).status_code == 200
    # Больше 4300 цифр int() не разбирает вовсе: не 500, а как свежая сборка.
    assert client.get("/v1/meta", headers={"X-App-Build": "9" * 5000}).status_code == 200
    assert client.get("/v1/meta", headers=new).json()["min"] == 8
    monkeypatch.setattr(settings, "min_build", 0)
    assert "min" not in client.get("/v1/meta").json()
    assert client.get("/v1/meta", headers=old).status_code == 200


def test_rooms_for_a_day_in_the_sheet_and_404_outside(client):
    body = client.get("/v1/rooms?date=2026-09-08").json()
    assert body["date"] == "2026-09-08" and body["buildings"] and "1" in body["busy"]
    assert client.get("/v1/rooms?date=2026-12-31").status_code == 404
    assert client.get("/v1/rooms?date=вчера").status_code == 400


def test_rooms_on_a_sunday_are_for_the_next_day_in_the_sheet(client, monkeypatch):
    """Воскресенья в листе нет — вкладка открывается на понедельнике, а не 404."""
    from whensclass.api import routes

    monkeypatch.setattr(routes, "_today", lambda: dt.date(2026, 9, 6))
    for path in ("/v1/rooms", "/v1/rooms?date=2026-09-06"):
        body = client.get(path).json()
        assert body["date"] == "2026-09-07" and body["days"][0] == "2026-09-07", path


def test_rooms_tell_how_many_groups_do_not_have_the_day_yet(fixture_csv, monkeypatch):
    """Следующую неделю колледж выложил больше чем половине групп, но не всем:
    их кабинеты не учтены, и ответ говорит, скольких групп это касается."""
    from whensclass.api import routes

    monkeypatch.setattr(routes, "_today", lambda: dt.date(2026, 9, 3))
    snapshot = parse_csv(fixture_csv, "лист", FIXTURE)
    late = [g.id for g in snapshot.groups][:2]
    for gid in late:
        for d in list(snapshot.schedule[gid]):
            if d >= dt.date(2026, 9, 7):
                del snapshot.schedule[gid][d]
    app = FastAPI()
    app.include_router(router)
    app.state.store = FakeStore(snapshot)
    app.state.refresher = FakeRefresher()
    client = TestClient(app)
    assert client.get("/v1/rooms?date=2026-09-10").json()["unpublished"] == 2
    assert "unpublished" not in client.get("/v1/rooms?date=2026-09-04").json()


def test_home_gzip_preserves_schedule_and_notice_without_duplicate_fields(client, tmp_path, monkeypatch):
    from whensclass.api import home

    monkeypatch.setattr(home, "state_dir", lambda: tmp_path)
    notice = tmp_path / "notice.json"
    until = dt.datetime.now(dt.UTC) + dt.timedelta(hours=1)
    notice.write_text(json.dumps({"text": "Вход со двора", "until": until.isoformat()}))
    path = "/v2/home/isp-924-2?from=2026-09-07&days=7"
    with client.stream("GET", path, headers={"Accept-Encoding": "gzip"}) as response:
        assert response.status_code == 200 and response.headers["Content-Encoding"] == "gzip"
        wire = b"".join(response.iter_raw())
        assert len(wire) <= 14_000
        body = json.loads(gzip.decompress(wire))
        tag = response.headers["ETag"]
    v1 = client.get("/v1/schedule/isp-924-2?from=2026-09-07&days=7&marks=1").json()
    assert body["meta"]["gen"] == v1["gen"]
    assert "gen" not in body["schedule"] and "v" not in body["schedule"]
    assert body["schedule"]["days"] == v1["days"]
    assert body["notice"]["text"] == "Вход со двора"
    assert client.get("/v1/meta").json()["notice"] == body["notice"]
    unchanged = client.get(path, headers={"If-None-Match": tag})
    assert unchanged.status_code == 304 and unchanged.content == b""
    rich = dict(body["notice"], id="yard", md="**Вход со двора**")
    notice.write_text(json.dumps(rich))
    edited = client.get(path, headers={"If-None-Match": tag})
    assert edited.status_code == 200 and edited.json()["notice"] == rich
    tag = edited.headers["ETag"]
    notice.write_text(json.dumps({"text": "Вход со двора", "until": dt.datetime.now(dt.UTC).isoformat()}))
    changed = client.get(path, headers={"If-None-Match": tag})
    assert changed.status_code == 200 and changed.json()["notice"] is None


def test_home_splits_at_wire_limit_and_checks_revision(client, monkeypatch):
    from whensclass.api import home

    start = dt.date(2026, 9, 7)
    rng = random.Random(1)
    data = [
        {"d": (start + dt.timedelta(days=i)).isoformat(),
         "l": [{"n": 1, "s": rng.randbytes(9300).hex()}]}
        for i in range(3)
    ]

    def presentation(_request, _snapshot, _group, first, days, *_args, **_kwargs):
        end = first + dt.timedelta(days=days)
        return {"g": "isp-924-2", "gn": "ИСП-924/2",
                "days": [day for day in data if first.isoformat() <= day["d"] < end.isoformat()]}

    monkeypatch.setattr(home, "group_schedule", presentation)
    path = "/v2/home/isp-924-2"
    params = {"from": start.isoformat(), "days": 3}
    received = []
    for _ in range(3):
        with client.stream("GET", path, params=params, headers={"Accept-Encoding": "gzip"}) as response:
            assert response.status_code == 200
            wire = b"".join(response.iter_raw())
        assert len(wire) <= 14_000
        body = json.loads(gzip.decompress(wire))
        assert len(body["schedule"]["days"]) == 1
        received.extend(body["schedule"]["days"])
        params = body.get("next")
    assert params is None and received == data
    refused = client.get(path, params={"from": start.isoformat(), "rev": "outdated"})
    assert refused.status_code == 409
    no_gzip = client.get(path, params={"from": start.isoformat()}, headers={"Accept-Encoding": "gzip;q=0"})
    assert no_gzip.status_code == 413
