"""Компактный ответ первого экрана с ограничением на размер тела."""

import datetime as dt
import gzip
import json
from hashlib import blake2b

from fastapi import Request, Response

from ..config import settings
from ..service.bells import snapshot_bells
from ..service.notice import read_notice
from ..service.refresher import state_dir
from .etag import etag_for, matches
from .native_schedule import group_schedule
from .payloads import _iso, meta_payload, teacher_answer

HOME_LIMIT = 14_000
HOME_META = ("gen", "status", "refresh", "since", "checked", "calendar", "min", "src_url")


def accepted_encoding(header: str) -> str | None:
    qualities = {}
    for token in header.split(","):
        name, _, parameters = token.strip().partition(";")
        key, _, value = parameters.strip().partition("=")
        try:
            q = float(value) if key.lower() == "q" else 1.0
        except ValueError:
            q = 0.0
        qualities[name.strip().lower()] = q if 0 <= q <= 1 else 0.0
    identity = qualities.get("identity", 0.0 if qualities.get("*") == 0 else 1.0)
    if qualities.get("gzip", qualities.get("*", 0.0)) > 0:
        return "gzip"
    return "identity" if identity > 0 else None


def home_response(
    request: Request,
    meta: dict,
    schedule: dict,
    start: dt.date,
    days: int,
    revision: str,
) -> Response:
    encoding = accepted_encoding(request.headers.get("accept-encoding", ""))
    headers = {"Vary": "Accept-Encoding", "Cache-Control": "public, no-cache"}
    if encoding is None:
        return Response(status_code=406, headers=headers)
    compact = {key: value for key, value in schedule.items() if key not in {"v", "gen"}}
    entries = compact.pop("days")
    for entry in entries:
        if "col" in entry:
            for lesson in entry["l"]:
                if lesson.get("col") == entry["col"]:
                    lesson.pop("col")
    body = {
        "v": 2,
        "meta": {key: meta[key] for key in HOME_META if key in meta},
        "notice": meta.get("notice"),
        "schedule": compact,
        "rev": revision,
    }
    for count in range(days, 0, -1):
        following = (start + dt.timedelta(days=count)).isoformat()
        compact["days"] = [entry for entry in entries if entry["d"] < following]
        if count < days:
            body["next"] = {"from": following, "days": days - count, "rev": revision}
        raw = json.dumps(body, ensure_ascii=False, separators=(",", ":")).encode()
        encoded = gzip.compress(raw, compresslevel=6, mtime=0) if encoding == "gzip" else raw
        if len(encoded) > HOME_LIMIT:
            continue
        tag = etag_for(raw)
        headers["ETag"] = tag
        if matches(request.headers.get("if-none-match"), tag):
            return Response(status_code=304, headers=headers)
        headers["Content-Encoding"] = encoding
        return Response(encoded, headers=headers, media_type="application/json")
    return Response(
        '{"error":"один день превышает лимит ответа"}',
        status_code=413,
        headers=headers,
        media_type="application/json",
    )


def outward(snapshot, refresher, today: dt.date) -> tuple[str, dt.datetime | None, str | None]:
    """Что видно наружу: (status, since, err).

    Непрочитанные дни при здоровом обновлении — тоже stale: старые версии
    приложения других пометок не знают, и сбой у них лучше, чем прежние пары
    без знака. Новые читают `refresh` и `unread` в /v1/meta.
    """
    affected = snapshot.unread_from(today) if snapshot is not None else set()
    if refresher.status != "ok" or not affected:
        return refresher.status, refresher.failing_since, refresher.last_error
    return "stale", snapshot.unread_since, "не прочитаны дни: " + snapshot.unread_summary(affected)


def calendar_stamp(request: Request) -> str | None:
    calendar = getattr(request.app.state, "calendar", None)
    return calendar.read_at if calendar is not None else None


def meta_body(snapshot, generated, refresher, calendar_at: str | None, today: dt.date) -> dict:
    status, since, error = outward(snapshot, refresher, today)
    body = meta_payload(snapshot, generated, status,
                        refresher.checked_at, today=today,
                        failing_since=since, error=error, refresh=refresher.status,
                        editing=refresher.status != "ok" and refresher.editing(),
                        calendar_at=calendar_at)
    if notice := read_notice(state_dir(), dt.datetime.now(dt.UTC)):
        body["notice"] = notice
    return body


def home_page(request: Request, subject_id: str, today: dt.date, max_from_days: int) -> Response:
    query = request.query_params
    kind, length = query.get("kind", "group"), query.get("days", "1")
    try:
        start = dt.date.fromisoformat(query["from"]) if "from" in query else today
    except ValueError:
        return _json_response_error(422, "from — дата в формате YYYY-MM-DD")
    if kind not in {"group", "teacher"} or length not in {str(n) for n in range(1, 15)}:
        return _json_response_error(422, "допустимы kind group или teacher и days от 1 до 14")
    if abs((start - today).days) > max_from_days:
        return _json_response_error(422, f"from дальше {max_from_days} дней от сегодня")
    days = int(length)
    store, refresher = request.app.state.store, request.app.state.refresher
    snapshot, generated, teachers = store.read_view(include_teachers=kind == "teacher")
    if snapshot is None or generated is None:
        return _json_response_error(503, "расписание ещё не загружено")
    calendar_at = calendar_stamp(request)
    version = (generated.astimezone(dt.UTC).isoformat(timespec="microseconds"), today.isoformat(),
               calendar_at, kind, subject_id, snapshot_bells(snapshot))
    encoded = json.dumps(version, ensure_ascii=False, separators=(",", ":")).encode()
    revision = blake2b(encoded, digest_size=12).hexdigest()
    if "rev" in query and query["rev"] != revision:
        return _json_response_error(409, "снимок изменился, начните с первой страницы")
    schedule = None
    if kind == "teacher":
        if teachers is None:
            return _json_response_error(503, "расписание ещё не загружено")
        schedule = teacher_answer(
            snapshot, teachers, store.known_teacher, subject_id, start, days,
            generated, bells=snapshot_bells(snapshot), today=today, marks=True,
        )
        if schedule is None:
            return _json_response_error(404, "расписание не найдено")
    backend = getattr(request.app.state, "native_schedule", None)
    if backend is not None and getattr(request.app.state, "native_home", True):
        source = getattr(request.app.state, "calendar", None)
        calendar = source.states(subject_id) if source is not None and kind == "group" else None
        checked, failing = refresher.checked_at, refresher.failing_since
        options = {
            "state": {
                "status": refresher.status, "checked": _iso(checked) if checked else None,
                "failing_since": _iso(failing) if failing else None, "calendar": calendar_at,
                "min_build": settings.min_build,
                "editing": refresher.status != "ok" and refresher.editing(),
            },
            "notice": read_notice(state_dir(), dt.datetime.now(dt.UTC)),
            "revision": revision, "schedule": schedule,
            "encoding": accepted_encoding(request.headers.get("accept-encoding", "")),
            "if_none_match": request.headers.get("if-none-match"),
        }
        rendered = backend.home(snapshot, subject_id, start, days, generated, today, calendar, options)
        if rendered is not None:
            header, content = rendered
            status = header["status"]
            headers = {"Vary": "Accept-Encoding", "Cache-Control": "public, no-cache"} if status != 404 else {}
            for key, name in (("etag", "ETag"), ("encoding", "Content-Encoding")):
                if header.get(key):
                    headers[name] = header[key]
            return Response(
                content, status_code=status, headers=headers,
                media_type="application/json" if status in (200, 404, 413) else None,
            )
    if kind == "group":
        schedule = group_schedule(request, snapshot, subject_id, start, days, generated, today, True)
    if schedule is None:
        return _json_response_error(404, "расписание не найдено")
    meta = meta_body(snapshot, generated, refresher, calendar_at, today)
    return home_response(request, meta, schedule, start, days, revision)


def _json_response_error(status: int, error: str) -> Response:
    return Response(
        json.dumps({"error": error}, ensure_ascii=False, separators=(",", ":")),
        status_code=status, media_type="application/json",
    )
