"""Запуск Rust-разборщика из службы с прежним снимком и сверкой спорных дней."""

import csv
import datetime as dt
import json
import logging
import subprocess
from dataclasses import asdict, dataclass
from pathlib import Path
from time import perf_counter

from ..domain.models import (
    ChangedAgainstPrevious,
    SheetNotFound,
    SheetTooSmall,
    Snapshot,
    SourceFormatChanged,
)
from ..service.clock import RefreshTimeout, remaining
from ..storage.snapshot_store import _from_dict, _to_dict
from .csv_schedule import FULL_SHEET
from .groups import _warn_once
from .teacher_sheet import TeacherPair

log = logging.getLogger(__name__)
_ROOT = Path(__file__).resolve().parents[4]
BINARY = _ROOT / "bin" / "whensclass-parser"
if not BINARY.is_file():
    BINARY = _ROOT / "server/rust-parser/target/release/whensclass-parser"


class ParserUnavailable(RuntimeError):
    """Отказ процесса, при котором служба держит последний принятый снимок."""


def _run(binary, args, data):
    timeout = remaining(30)
    try:
        run = subprocess.run([binary, *args], input=data, capture_output=True, check=True, timeout=timeout)
    except (OSError, subprocess.SubprocessError) as exc:
        if isinstance(exc, subprocess.TimeoutExpired) and timeout < 30:
            raise RefreshTimeout("время обновления истекло при разборе листа") from exc
        raise ParserUnavailable(f"Rust-парсер недоступен ({type(exc).__name__})") from exc
    remaining()
    return run


def publish_snapshot(path: Path, data: bytes) -> None:
    try:
        run = _run(BINARY, ["--publish", path.parent], data)
        if run.stdout != b"ok":
            raise ParserUnavailable("нет подтверждения записи снимка")
    except (ParserUnavailable, RefreshTimeout) as exc:
        # Процесс мог завершиться между заменой файла и ответом. Память и
        # диск должны перейти на одну версию даже на границе тайм-аута.
        try:
            if path.read_bytes() == data:
                return
        except OSError:
            pass
        if isinstance(exc, RefreshTimeout):
            raise
        raise OSError("Rust не подтвердил запись снимка") from exc
    for warning in run.stderr.decode(errors="replace").splitlines():
        log.warning("%s", warning)


def parse_auxiliary(mode, data):
    run = _run(BINARY, [mode], json.dumps(data, ensure_ascii=False).encode())
    try:
        result = json.loads(run.stdout)
    except ValueError as exc:
        raise ParserUnavailable("Rust вернул некорректный ответ") from exc
    if isinstance(result, dict):
        if "Ok" in result:
            return result["Ok"]
        if "Err" in result:
            raise ValueError(result["Err"])
    raise ParserUnavailable(f"нужен Rust-парсер с поддержкой {mode}")


def parse_native(text, sheet_title, gid, limits, around, previous, teacher_pairs, binary):
    evidence = {}
    request = {
        "text": text,
        "sheet_title": sheet_title,
        "gid": gid,
        "limits": asdict(limits),
        "around": around.isoformat() if around else None,
        "previous": _to_dict(previous) if previous is not None else None,
        "request_teacher_pairs": teacher_pairs is not None,
        "teacher_pairs": evidence,
    }
    response = _request(binary, [], request, teacher_pairs)
    if "error" in response:
        raise _failure(response["error"])
    return _snapshot(response["snapshot"])


def _request(binary, args, request, teacher_pairs):
    evidence = request["teacher_pairs"]
    while True:
        run = _run(binary, args, json.dumps(request, ensure_ascii=False).encode())
        try:
            if args == ["--window"]:
                header, _, body = run.stdout.partition(b"\n")
                response = json.loads(header)
                response["snapshot"] = body or None
                del body
            else:
                response = json.loads(run.stdout)
        except ValueError as exc:
            raise ParserUnavailable("Rust вернул некорректный ответ") from exc
        if "teacher_days" not in response:
            break
        days = response["teacher_days"]
        if teacher_pairs is None or not days or any(day in evidence for day in days):
            raise RuntimeError("неверный запрос листа преподавателей")
        for day in days:
            evidence[day] = [
                {"number": p.number, "subject": p.subject, "group": p.group}
                for p in teacher_pairs(dt.date.fromisoformat(day))
            ]
        # Rust уже разобрал эти дни с пустым списком. Повтор нужен, только
        # если появились данные для сверки или прежний бинарник вернул одни даты.
        if not any(evidence[day] for day in days) and ("snapshot" in response or "error" in response):
            break
        del run, response

    for warning in run.stderr.decode(errors="replace").splitlines():
        _warn_once(("rust", warning), "%s", warning)
    return response


def _failure(error):
    message = error["message"]
    match error["kind"]:
        case "SheetNotFound":
            return SheetNotFound(message)
        case "SheetTooSmall":
            starts = error["starts"]
            return SheetTooSmall(message, dt.date.fromisoformat(starts) if starts else None)
        case "SourceFormatChanged":
            return SourceFormatChanged(message)
        case "ChangedAgainstPrevious":
            return ChangedAgainstPrevious(message)
        case "ValueError":
            return ValueError(message)
        case "Error":
            return csv.Error(message)
        case _:
            raise ParserUnavailable("неизвестный ответ Rust-парсера")


def _snapshot(data):
    snapshot = _from_dict(data)
    snapshot.unnamed = {int(col): count for col, count in data.get("unnamed", {}).items()}
    snapshot.day_rows = {dt.date.fromisoformat(day): row for day, row in data.get("day_rows", {}).items()}
    return snapshot


@dataclass
class ParsedWindow:
    snapshot: Snapshot | None
    encoded: bytes | None
    pending: bool
    dropped: dict[str, str]
    next_rejected: tuple[str, str] | None
    error: Exception | None
    warnings: list[str]
    cleared_since: dict[str, str]
    recheck: bool
    emptied: list[tuple[str, dt.date, int]]


def parse_window(
    texts, today, limits, previous, accepting, unavailable, teacher_pairs, calendar, cleared_since,
    *, canary=False,
) -> ParsedWindow:
    """Разбор и сверка всех листов за один запуск с общей историей групп."""
    request = {
        "sheets": [{"title": title or f"gid {gid}", "gid": gid, "text": text}
                   for title, gid, text, _ in texts],
        "today": today.isoformat(), "limits": asdict(limits),
        "checked": dt.datetime.now(dt.UTC).isoformat(), "cleared_since": cleared_since,
        "previous": _to_dict(previous) if previous is not None else None,
        "teacher_pairs": {}, "accepting": accepting, "canary": canary,
        "unavailable": [{"title": title or f"gid {gid}", "gid": gid,
                         "rejected": str(exc) if isinstance(exc, SourceFormatChanged) else None}
                        for title, gid, exc in unavailable],
        "calendar": {g.id: calendar(g.id) or {} for g in previous.groups}
        if calendar and previous else {},
    }
    started = perf_counter()
    response = _request(BINARY, ["--window"], request, teacher_pairs)
    decision = response.get("decision")
    error = None
    match decision:
        case "rejected":
            error = _failure(response["error"])
            if response["title"] is not None:
                error.title = response["title"]
        case "fetch_failed":
            error = unavailable[response["index"]][2]
        case "pending" | "empty" | "accept":
            pass
        case _:
            raise ParserUnavailable("нужен Rust-парсер с проверкой готовности окна")
    encoded = response["snapshot"]
    if (decision == "accept") != (encoded is not None):
        raise ParserUnavailable("несогласованный ответ Rust-парсера")
    try:
        snapshot = _from_dict(json.loads(encoded)) if encoded else None
    except (ValueError, KeyError, TypeError, AttributeError) as exc:
        raise ParserUnavailable("Rust вернул некорректный снимок") from exc
    log.info("окно из %d листов разобрано на Rust за %.3f с", len(texts), perf_counter() - started)
    review = response["review"]
    rejected = response["next_rejected"]
    return ParsedWindow(
        snapshot, encoded,
        decision == "pending",
        response["dropped"],
        (rejected[0], rejected[1]["message"]) if rejected else None,
        error,
        response["warnings"],
        review["cleared_since"],
        response["recheck"],
        [(name, dt.date.fromisoformat(day), count) for name, day, count in review["emptied"]],
    )


def parse_group_sheet(
    text, sheet_title, gid, limits=FULL_SHEET, around=None, previous=None, teacher_pairs=None,
):
    started = perf_counter()
    snapshot = parse_native(text, sheet_title, gid, limits, around, previous, teacher_pairs, BINARY)
    log.info("лист %s разобран на Rust за %.3f с", gid, perf_counter() - started)
    return snapshot


def parse_teacher_sheet(text, binary=None):
    run = _run(binary or BINARY, ["--teacher-sheet"], text.encode())
    try:
        pairs = json.loads(run.stdout)
        return [TeacherPair(**(entry | {"day": dt.date.fromisoformat(entry["day"])})) for entry in pairs]
    except (ValueError, KeyError, TypeError) as exc:
        raise ParserUnavailable("Rust не вернул данные листа преподавателей") from exc
