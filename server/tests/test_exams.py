import csv
import io
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from whensclass.main import app
from whensclass.service.exams import parse_exams


def sheet():
    buf = io.StringIO()
    csv.writer(buf).writerows([
        ["Группа", "21.12.2026\nпонедельник", "", "22.12.2026", ""],
        ["", "дисциплина", "аудитория", "дисциплина", "аудитория"],
        ["А-101 и А-102", "Консультация\nПредмет", "14:20", "Предмет", "каб. 101"],
        ["", "Консультация Б", "16:00", "Преподаватель", ""],
        ["Б-101", "", "", "Предмет", "12:30"],
    ])
    return buf.getvalue()


def test_exams_keep_continuations_with_their_group_and_date():
    first, second, third = parse_exams(sheet())
    assert (first["group"], first["date"]) == ("А-101 и А-102", "2026-12-21")
    assert first["parts"] == [
        {"text": "Консультация\nПредмет", "place": "14:20"}, {"text": "Консультация Б", "place": "16:00"},
    ]
    assert [event["time"] for event in first["events"]] == ["14:20", "16:00"]
    assert second["events"] == [{"title": "Предмет", "details": ["Преподаватель"], "time": "", "place": "каб. 101"}]
    assert second["parts"][-1] == {"text": "Преподаватель", "place": ""}
    assert third["group"] == "Б-101" and third["date"] == "2026-12-22"
    with pytest.raises(ValueError):
        parse_exams(sheet().replace("аудитория", ""))


def test_exams_endpoint(monkeypatch):
    client = TestClient(app)
    source = SimpleNamespace(payload=None)
    monkeypatch.setattr(app.state, "exams", source, raising=False)
    assert client.get("/v1/exams").status_code == 503
    source.payload = {"v": 1, "rows": parse_exams(sheet())}
    response = client.get("/v1/exams")
    assert response.json() == source.payload
    assert client.get("/v1/exams", headers={"If-None-Match": response.headers["etag"]}).status_code == 304
    fresh = client.get("/v2/exams")
    assert fresh.json() == source.payload
    assert client.head("/v2/exams", headers={"If-None-Match": response.headers["etag"]}).status_code == 304


def test_exam_link_refresh_and_opt_in(tmp_path, monkeypatch):
    import datetime as dt

    from whensclass.push.service import Push
    from whensclass.service import exams

    url = "https://example.org/exam-test"
    raw = sheet().replace("2026", "2099")
    jobs = []
    push = Push(tmp_path, object())
    push.clock = lambda: dt.datetime(2099, 12, 21, 12)
    push._subs = {str(i): {"endpoint": str(i), "kind": "group", "id": gid, "changes": on}
                  for i, (gid, on) in enumerate([("a-101", True), ("a-102", False), ("b-101", True)])}
    monkeypatch.setattr(push, "_dispatch", jobs.extend)
    monkeypatch.setattr(exams.gsheets, "throttled", lambda: False)
    monkeypatch.setattr(exams.sheet_index, "list_sheets", lambda **kw: [
        SimpleNamespace(hidden=False, title="График промежуточной аттестации", gid="1")])
    monkeypatch.setattr(exams.gsheets, "fetch_sheet_csv", lambda *args: raw)
    # Ссылка старой версии уже была в ячейке: миграция и рестарт не рассылают её как новую.
    raw = raw.replace("16:00", "16:00 " + url + "-old")
    exams.write_json(tmp_path / "exams.json", {"v": 1, "rows": parse_exams(raw)})
    source = exams.ExamsSource(tmp_path, on_links=push.exam_links)
    source.refresh()
    assert not jobs
    raw = raw.replace("14:20", "14:20 " + url)
    source.refresh()
    assert len(jobs) == 1
    assert jobs[0].sub["id"] == "a-101"
    notice = jobs[0].message["notification"]
    assert notice["title"] == "Ссылка на экзамен" and notice["navigate"].endswith("#exams")
    assert url not in notice["body"]
    event = source.payload["rows"][0]["events"][0]
    assert event["links"] == [url] and url in event["place"]
    source.refresh()
    exams.ExamsSource(tmp_path, on_links=push.exam_links).refresh()
    assert len(jobs) == 1


def test_exam_link_for_teacher_waits_until_morning(tmp_path, monkeypatch):
    import datetime as dt

    from whensclass.push.service import Push
    from whensclass.service.exams import linked_events, prepare_links

    rows = parse_exams(sheet().replace("Преподаватель", "Кварц Ян Ильич").replace("каб. 101", "каб. 101 https://example.org/exam"))
    prepare_links(rows)
    added = list(linked_events(rows))
    assert added[0][1]["audience"] == ["group:a-101", "group:a-102", "teacher:kvarc-yan-ilich"]
    jobs = []
    push = Push(tmp_path, object())
    push.clock = lambda: dt.datetime(2026, 12, 21, 22, 12)
    push._subs = {"teacher": {"endpoint": "teacher", "kind": "teacher", "id": "kvarc-yan-ilich", "changes": True}}
    monkeypatch.setattr(push, "_dispatch", jobs.extend)
    push.exam_links(added)
    assert not jobs
    push._release(dt.date(2026, 12, 22))
    assert [job.message["notification"]["title"] for job in jobs] == ["Ссылка на экзамен"]
