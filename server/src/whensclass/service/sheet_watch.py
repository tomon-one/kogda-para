"""Слежка за книгой: не появился ли в ней лист, которого служба ещё не видела.

Часть `Refresher`: поля заводит его __init__. Имена виденных листов — на диске
(seen_titles.json), чтобы перезапуск не терял базовую линию.
"""

from __future__ import annotations

import datetime as dt
import fcntl
import logging
import time
from contextlib import contextmanager
from functools import lru_cache

from ..config import settings
from ..parser.native import ParserUnavailable, parse_auxiliary
from ..sources import gsheets, sheet_index
from .bells import BELLS
from .clock import RefreshTimeout, _zone, refresh_budget

log = logging.getLogger(__name__)


@contextmanager
def refresh_slot(directory):
    """Канарейка и служба читают одну книгу и обновляют общий индекс листов."""
    with (directory / "refresh.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            yield False
        else:
            yield True


@lru_cache(maxsize=1)
def _daily(starts, hours, interval, before, day, start, recheck, retry, book_retry):
    """Между изменениями звонков и сбоями план на весь день уже рассчитан."""
    runs = parse_auxiliary("--sheets", {"daily": {
        "starts": starts, "hours": hours, "interval": interval, "before": before,
        "day": day, "start": start, "recheck": recheck, "retry": retry, "book_retry": book_retry,
    }})
    return {minute: action for start, end, action in runs for minute in range(start, end + 1)}


class SheetWatch:
    """Слежка за книгой; методы `Refresher`."""

    def _init_watch(self) -> None:
        # При недоступном диске продолжаем наблюдение в памяти.
        self._unsaved_watch = {}
        self._last_run: tuple[str, int] | None = None
        self._retry: tuple[str, int, str | None, bool, bool] | None = None
        self._book_retry: tuple[str, int, str] | None = None
        self._retryable = False

    @refresh_budget()
    def poll(self, now: dt.datetime | None = None) -> None:
        """Один заход на минуту, даже если совпали несколько поводов."""
        now = now or dt.datetime.now(_zone())
        first, last = settings.active_hours
        if not first <= now.hour <= last or gsheets.throttled():
            return
        day = now.date().isoformat()
        minute = now.hour * 60 + now.minute
        snapshot = self.store.snapshot
        grid = snapshot.bells.get(now.date()) if snapshot else None
        try:
            action = _daily(
                tuple(start for start, _ in (grid or BELLS).values()), settings.active_hours,
                settings.refresh_minutes, settings.refresh_before_lesson_minutes,
                day, minute if self.checked_at is None and self._last_run is None else None,
                self._recheck, self._retry, self._book_retry,
            ).get(minute)
        except ParserUnavailable:
            with self._lock:
                self._fail("Не удалось получить график проверок расписания")
                self._publish_refresh_status()
            return
        if not action:
            return

        with refresh_slot(self.state_dir) as acquired, sheet_index.book_view() as book:
            if not acquired or self._last_run == (day, minute):
                return
            self._last_run = day, minute
            started = time.monotonic()
            # Поиск новой вкладки сам обновляет расписание, в том числе при отказе разбора.
            watch = bool(action["watch"]) and not settings.freeze
            searched = watch and self._look() is not None
            refresh = action["refresh"]
            run = bool(refresh) and not searched and not gsheets.throttled()
            if run:
                self.refresh(today=now.date(), force=action["force"])

            # Отсчитываем паузу с момента сбоя, включая время долгого запроса.
            end = now + dt.timedelta(seconds=time.monotonic() - started)
            failed = day, end.hour * 60 + end.minute
            if watch:
                retry_book = book.failure and (
                    isinstance(book.failure, RefreshTimeout) or sheet_index._is_network(book.failure)
                )
                self._book_retry = (*failed, action["watch"]) if retry_book else None
            if searched or run:
                self._retry = (*failed, refresh, action["force"], searched) if self._retryable else None

    def look_for_new_sheet(self) -> bool:
        """Не появился ли в книге лист, которого мы ещё не видели.

        Проверка дешёвая: один маленький запрос к Sheets API. Нужна ради
        перехода между листами — самого опасного места в службе: о неделе,
        выложенной в пятницу днём, утренний поиск узнал бы только в субботу.
        Без ключа Sheets API список листов не получить — тогда просто False.
        """
        if settings.freeze:
            return False
        with self._lock, refresh_budget(), sheet_index.book_view():
            return bool(self._look())

    def _look(self) -> bool | None:
        """None, если список листов не потребовал обновлять расписание."""
        with sheet_index.book_view() as book:
            try:
                sheets = sheet_index.list_sheets()
                # Сохранённый список годится для выгрузки известных вкладок,
                # но по нему нельзя судить о появлении или удалении листа.
                if book.failure:
                    return None
                result = parse_auxiliary("--sheets", {"watch": {
                    "titles": [(s.title, s.hidden) for s in sheets],
                    "directory": str(self.state_dir), **self._unsaved_watch,
                }})
            except Exception as exc:
                book.failure = exc
                log.warning("список листов не посмотрелся: %s", sheet_index.hide_key(exc))
                return None

        self._unsaved_watch = {}
        if result["error"]:
            log.warning("список вкладок не записался: %s", result["error"])
            self._unsaved_watch = {"seen": result["titles"], "retry": result["retry"]}
        if not result["fresh"]:
            return None

        log.info("в книге появился лист: %s — ищу заново", ", ".join(result["fresh"]))
        changed = self.refresh(force=True)
        if result["retry"]:
            try:
                accepted = parse_auxiliary("--sheets", {"watched": {
                    "directory": str(self.state_dir), "retry": result["retry"],
                }})
            except (ParserUnavailable, RefreshTimeout) as exc:
                log.warning("проверка принятых вкладок отложена: %s", exc)
            else:
                if accepted["error"]:
                    log.warning("очередь вкладок не записалась: %s", accepted["error"])
                if self._unsaved_watch or accepted["error"]:
                    self._unsaved_watch = {"seen": result["titles"], "retry": accepted["retry"]}
        return changed
