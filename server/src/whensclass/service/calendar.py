"""Календарный график сессий, каникул и практики обновляется отдельно от расписания.

При сбое сохраняются прежние пометки. График не заменяет пары и не меняет статус
обновления основного расписания.
"""

from __future__ import annotations

import datetime as dt
import json
import logging
import pathlib
import re
import zoneinfo
from collections.abc import Callable

from ..config import settings
from ..parser import calendar as parser
from ..sources import gsheets, sheet_index
from ..storage.atomic import write_json
from .bells import WINTER_BREAK_END, WINTER_SESSION_END, WINTER_SESSION_START

log = logging.getLogger(__name__)

# Год в названии «Календарный график 2026-2027г.» меняется каждый учебный год.
_IS_CALENDAR = re.compile(r"календарн", re.IGNORECASE)

# В объявлении колледжа границы зимних периодов заданы по дням, в листе — по неделям.
_PRE_SESSION = (WINTER_SESSION_START - dt.timedelta(days=1)).isoformat()
_WINTER_BREAK = {
    (WINTER_SESSION_END + dt.timedelta(days=offset)).isoformat(): parser.HOLIDAYS
    for offset in range(1, (WINTER_BREAK_END - WINTER_SESSION_END).days + 1)
}


class CalendarSource:
    def __init__(
        self,
        directory: pathlib.Path,
        groups: Callable[[], dict[str, str]] | None = None,
    ) -> None:
        """[groups] — имя группы в листе → id в расписании, на момент чтения."""
        self.groups = groups or dict
        self.now = lambda: dt.datetime.now(zoneinfo.ZoneInfo(settings.timezone))
        self.path = directory / "calendar.json"
        # {"sheet": ..., "updated": ..., "groups": {id: {дата: состояние}}}
        self.payload: dict | None = None
        self._pending_write = False
        # При сбое разрешаем повторную попытку до следующего планового обновления.
        self.failed = False
        try:
            self.payload = json.loads(self.path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            pass
        except (OSError, ValueError) as exc:
            log.warning("calendar.json не читается (%s) — начну с пустого", exc)

    @property
    def read_at(self) -> str | None:
        return (self.payload or {}).get("updated")

    def states(self, group_id: str) -> dict[str, str]:
        """Дни группы с пометкой: дата ISO → «session», «holidays», «practice»."""
        lesson_states = ((self.payload or {}).get("groups") or {}).get(group_id, {})
        states = {**lesson_states, **_WINTER_BREAK}
        last_day = WINTER_SESSION_END.isoformat()
        if states.get(last_day) == parser.HOLIDAYS:
            del states[last_day]
        if lesson_states.get(WINTER_SESSION_START.isoformat()) == parser.SESSION:
            if states.get(_PRE_SESSION) == parser.SESSION:
                del states[_PRE_SESSION]
            states[last_day] = parser.SESSION
        return states

    def refresh(self) -> None:
        # Сброс `failed` только после успешного чтения гарантирует повтор при раннем выходе.
        self.failed = True
        # При заморозке отключено и чтение графика. После неё сработает ближайшая попытка.
        if settings.freeze:
            return
        # Во время ограничения запросов Google сохраняется прежний график.
        if gsheets.throttled() and self.payload is not None:
            log.info("график: Google недавно ответил 429 — пропускаю заход")
            return
        try:
            sheets = [
                s for s in sheet_index.list_sheets(max_age=dt.timedelta(hours=6))
                if not s.hidden and s.gid and _IS_CALENDAR.search(s.title)
            ]
        except Exception as exc:  # сбой API: тревогу о нём шлёт list_sheets
            log.warning("график: список листов не получен (%s)", sheet_index.hide_key(exc))
            return
        if not sheets:
            # График может исчезнуть при правке книги, поэтому сохраняем прежний снимок.
            log.warning("график: листа в книге нет — отдаётся прежний")
            return
        sheet = sheets[-1]
        try:
            text = gsheets.fetch_sheet_csv(sheet.gid, sheet.title)
            parsed = parser.parse(text, set(self.groups()), self.now().date())
        except Exception as exc:
            log.warning(
                "график: лист %r не прочитан: %s — отдаётся прежний",
                sheet.title, sheet_index.hide_key(exc),
            )
            return
        if not parsed:
            # Сдвиг колонок может дать пустой график, поэтому он не заменяет прежний.
            log.warning("график: в листе %r ничего не разобрано — отдаётся прежний", sheet.title)
            return
        ids = self.groups()
        body = {
            "sheet": sheet.title,
            "updated": self.now().astimezone(dt.UTC).isoformat(timespec="seconds"),
            "groups": {
                ids[name]: days
                for name, days in parsed.items()
                if name in ids
            },
        }
        self._put(body)
        self.failed = self._pending_write

    def refresh_if_failed(self) -> None:
        """Повторяем только неудачные загрузки, чтобы экономить общую квоту Google."""
        if self.failed and not settings.freeze:
            self.refresh()

    def _put(self, body: dict) -> None:
        old = dict(self.payload or {})
        old.pop("updated", None)
        fresh = dict(body)
        fresh.pop("updated", None)
        if old == fresh:
            # `updated` фиксирует изменение пометок. Повторяем только неудачную запись на диск.
            if not self._pending_write or self.payload is None:
                return
            body = self.payload
        else:
            self.payload = body
        try:
            write_json(self.path, body)
        except OSError as exc:
            # Свежий график остаётся в памяти, но при перезапуске загрузится прежний.
            log.error("график не записался на диск: %s", exc)
            self._pending_write = True
        else:
            self._pending_write = False
        log.info("график: %s, групп с пометками %d", body["sheet"], len(body["groups"]))
