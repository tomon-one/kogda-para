"""Лист пересдач обновляется независимо от расписания групп.

Если лист удалён из книги, возвращается пустой список. При ошибке чтения
сохраняется предыдущий список без изменения статуса расписания.
"""

from __future__ import annotations

import datetime as dt
import json
import logging
import pathlib
import re
import zoneinfo
from collections import Counter
from collections.abc import Callable
from dataclasses import asdict

from ..config import settings
from ..domain.teachers import TeacherIndex, _surname_initials
from ..parser.retakes import Redirect, Retake, parse_retakes
from ..sources import gsheets, sheet_index
from ..storage.atomic import write_json
from . import alerts

log = logging.getLogger(__name__)

_IS_RETAKES = re.compile(r"пересдач", re.IGNORECASE)
# При временных ошибках сети и Google (429, 5xx, тайм-аут) откладываем оповещение
# и показываем прежний список.
NETWORK_GRACE = dt.timedelta(hours=3)
# В подсказке достаточно нескольких самых частых предметов преподавателя.
SUBJECTS_SHOWN = 3


def _who(index: TeacherIndex | None, name: str) -> tuple[str | None, list[str]]:
    """Определяет id и текущие предметы преподавателя по фамилии и инициалам.

    Нужно единственное совпадение среди преподавателей с занятиями. Предмет пересдачи
    может относиться к прошлому году, поэтому перечень подписан «ведёт сейчас».
    """
    if index is None:
        return None, []
    key = _surname_initials(name)
    if not key[0] or not key[1]:
        return None, []
    found = [tid for tid, full in index.names.items() if _surname_initials(full) == key and index.schedule.get(tid)]
    if len(found) != 1:
        return None, []
    tid = found[0]
    # Лишние точки на краях названия не должны разделять один предмет на несколько.
    counts = Counter(x.lesson.subject.strip(" .,;") for lessons in index.schedule[tid].values() for x in lessons)
    return tid, [subject for subject, _ in counts.most_common(SUBJECTS_SHOWN)]


def _row(row: Retake, index: TeacherIndex | None) -> dict:
    tid, subjects = (None, []) if row.commission else _who(index, row.teacher)
    return {
        "teacher": row.teacher, "dates": row.dates, "time": row.time, "room": row.room,
        "slots": [{"from": s.start.isoformat(), "to": s.end.isoformat(), "time": s.time} for s in row.slots],
        "teacher_id": tid, "subjects": subjects,
    }


def _redirect(redirect: Redirect, index: TeacherIndex | None) -> dict:
    # По id клиент показывает полные имена и для замен.
    return {
        **asdict(redirect),
        "to_id": _who(index, redirect.to)[0],
        "teacher_ids": [_who(index, name)[0] for name in redirect.teachers],
    }


class RetakesSource:
    def __init__(self, directory: pathlib.Path, teachers: Callable[[], TeacherIndex | None] = lambda: None):
        self.teachers = teachers
        self.now = lambda: dt.datetime.now(zoneinfo.ZoneInfo(settings.timezone))
        self.path = directory / "retakes.json"
        # Тело ответа /v1/retakes; None — ещё ни разу не читали.
        self.payload: dict | None = None
        self._pending_write = False
        # Время первой ошибки в серии сетевых сбоев.
        self._network_since: dt.datetime | None = None
        try:
            self.payload = json.loads(self.path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            pass
        except (OSError, ValueError) as exc:
            log.warning("retakes.json не читается (%s) — начну с пустого", exc)

    def refresh(self) -> None:
        # Заморозка отключает и обновление пересдач.
        if settings.freeze:
            return
        # Во время паузы после ответа 429 используем прежний список, если он есть.
        if gsheets.throttled() and self.payload is not None:
            log.info("пересдачи: Google недавно ответил 429 — пропускаю заход")
            return
        try:
            sheets = [
                s for s in sheet_index.list_sheets(max_age=dt.timedelta(hours=1))
                if not s.hidden and s.gid and _IS_RETAKES.search(s.title)
            ]
        except Exception as exc:  # сбой API: тревогу о нём шлёт list_sheets
            log.warning("пересдачи: список листов не получен (%s)", sheet_index.hide_key(exc))
            return
        if not sheets:
            self._put({"title": None, "sheet": None, "rows": [], "redirects": []})
            return
        # Листов несколько — берём последний в книге: новые колледж добавляет в конец.
        sheet = sheets[-1]
        now = self.now()
        try:
            parsed = parse_retakes(gsheets.fetch_sheet_csv(sheet.gid, sheet.title), now.date())
        except Exception as exc:
            log.warning("пересдачи: лист %r не прочитан: %s", sheet.title, sheet_index.hide_key(exc))
            if sheet_index._is_network(exc):
                self._network_since = self._network_since or now
                if now - self._network_since < NETWORK_GRACE:
                    return
            alerts.notify(
                "retakes",
                f"Лист пересдач «{sheet.title}» не прочитан: {sheet_index.hide_key(exc)}. "
                "Отдаётся прежний список.",
                window=24 * 60 * 60,
            )
            return
        self._network_since = None
        alerts.forget("retakes")
        # Этап пересдач завершается по датам, даже если лист остался в книге.
        if (not parsed.rows and not parsed.redirects) or (parsed.last is not None and parsed.last < now.date()):
            self._put({"title": None, "sheet": None, "rows": [], "redirects": []})
            return
        index = self.teachers()
        self._put({
            "title": parsed.title,
            "sheet": sheet.title,
            "rows": [_row(r, index) for r in parsed.rows],
            "redirects": [_redirect(r, index) for r in parsed.redirects],
        })

    def _put(self, body: dict) -> None:
        old = dict(self.payload or {})
        old.pop("updated", None)
        if old == body:
            if not self._pending_write or self.payload is None:
                return
            body = self.payload
        else:
            body = {**body, "updated": dt.datetime.now(dt.UTC).isoformat(timespec="seconds")}
            self.payload = body
        try:
            write_json(self.path, body)
        except OSError as exc:
            # Новый список доступен в памяти до перезапуска, после него загрузится прежний.
            log.error("пересдачи не записались на диск: %s", exc)
            alerts.notify("retakes-disk", f"Пересдачи не записались на диск: {type(exc).__name__}.")
            self._pending_write = True
        else:
            self._pending_write = False
        log.info("пересдачи: %s, строк %d", body["sheet"] or "листа нет", len(body["rows"]))
