"""Поиск листа, покрывающего нужную дату.

Лист в книге живёт две-три недели и растёт на месте: «расписание групп
01.-05.09» стал «…01.-19.09» с тем же gid. Имя при этом врёт про даты, поэтому
годится только чтобы упорядочить кандидатов, а решение принимается по
содержимому. Читается лист только по gid — значит, список листов нужен из
Sheets API: без ключа gid нет, и служба честно уходит в stale.
"""

from __future__ import annotations

import datetime as dt
import logging
import pathlib
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import asdict, dataclass

import httpx

from ..config import settings
from ..domain.models import SheetNotFound
from ..parser.csv_schedule import Limits
from ..parser.native import parse_auxiliary
from ..service import alerts
from ..service.clock import RefreshTimeout, _today
from . import gsheets
from .gsheets import SheetInfo
from .sheet_memory import SheetIndex, _remember_miss

log = logging.getLogger(__name__)


def _api_error(exc: Exception) -> str:
    """Что сказать о сбое API наружу: код ответа или тип, без адреса и ключа."""
    response = getattr(exc, "response", None)
    code = getattr(response, "status_code", None)
    return f"ответ {code}" if code else type(exc).__name__


hide_key = gsheets.hide_key


# Последний список листов от Sheets API и когда он получен: при сбое API служба
# живёт им, а не выгружает книгу в xlsx — та gid не даёт.
_LIST_KEEP = dt.timedelta(hours=6)
_last_list: list[SheetInfo] = []
_last_list_at: dt.datetime | None = None


@dataclass
class BookView:
    sheets: list[SheetInfo] | None = None
    failure: Exception | None = None


_book = ContextVar[BookView | None]("refresh_book", default=None)
# Сколько раз подряд Sheets API не ответил. Мёртвый ключ (отозван, квота)
# иначе заметен, лишь когда кончится покрытие запомненного листа.
# Один отказ — чих, два подряд — тревога.
_api_failures = 0
API_FAILURES_TO_ALERT = 2
# 429 — не ключ: Google просит ходить реже, и выгрузке листа он отвечает так же.
_KEY_CODES = (400, 401, 403)


@contextmanager
def book_view(*, reset=False):
    """Поиск и слежка делят свежий список, пока жив текущий заход."""
    if not reset and (current := _book.get()) is not None:
        yield current
        return
    view = BookView()
    token = _book.set(view)
    try:
        yield view
    finally:
        _book.reset(token)


def list_sheets(max_age: dt.timedelta | None = None) -> list[SheetInfo]:
    """Список листов через Sheets API. Без ключа и без свежего списка — нет.

    При сбое API — последний удачный список, если ему меньше шести часов:
    gid листов от этого не меняются. С `max_age` список моложе него берётся
    без запроса: поиск листа расписания обновляет его раз в полчаса.
    """
    global _api_failures, _last_list, _last_list_at

    current = _book.get()
    if current is not None and current.sheets is not None:
        return current.sheets
    if current is not None and current.failure is not None:
        raise current.failure
    if max_age and _last_list and _last_list_at and dt.datetime.now(dt.UTC) - _last_list_at < max_age:
        return _last_list
    if not settings.sheets_api_key:
        # Без тревоги служба месяцами жила бы памятью листов: слежка, пересдачи
        # и сверка молча стоят, а заметно станет, только когда память кончится.
        alerts.notify(
            "key",
            "Ключа Sheets API нет в env: слежка за книгой, пересдачи и сверка стоят, "
            "расписание живёт запомненным листом до конца его покрытия. Вернуть "
            "WHENSCLASS_SHEETS_API_KEY — руководство по серверу, «Ключ Sheets API».",
        )
        raise SheetNotFound(
            "ключа Sheets API нет — gid листов взять неоткуда"
        )
    try:
        sheets = gsheets.list_sheets_via_api(settings.sheets_api_key)
    except RefreshTimeout:
        raise
    except Exception as exc:  # ключ протух, квота, сеть
        log.warning("Sheets API не ответил (%s)", hide_key(exc))
        # Отказом ключа считаются только ответы Google о ключе и квоте; сеть
        # — сетевой тревогой, чтобы на одну беду не пришли две.
        code = getattr(getattr(exc, "response", None), "status_code", None)
        if code in _KEY_CODES:
            _api_failures += 1
        if _api_failures >= API_FAILURES_TO_ALERT and code in _KEY_CODES:
            alerts.notify(
                "key",
                f"Sheets API не отвечает {_api_failures} раз подряд "
                f"({_api_error(exc)}). Без него gid листов не узнать: пока "
                "служба живёт запомненным листом, а когда его покрытие кончится, "
                "уйдёт в stale. Проверить ключ и его ограничение по адресу "
                "сервера — руководство по серверу, «Ключ Sheets API».",
            )
        now = dt.datetime.now(dt.UTC)
        if _last_list and _last_list_at and now - _last_list_at < _LIST_KEEP:
            log.info("список листов — прежний, от %s", _last_list_at)
            if current is not None:
                current.failure = exc
                current.sheets = _last_list
            return _last_list
        if _is_network(exc):
            if current is not None:
                current.failure = exc
            # Сеть — это сеть, и Google на минуту (429, 5xx) тоже: полчаса
            # льготы и сетевая тревога, как у выгрузки листа, а не «не нашёл
            # лист» со stale сразу.
            raise
        raise SheetNotFound(f"Sheets API не ответил: {_api_error(exc)}") from exc
    if _api_failures >= API_FAILURES_TO_ALERT:
        alerts.forget("key")
        # Тот же процесс, без перезапуска: ключ не меняли, Google вернулся сам.
        alerts.notify("key-ok", "Само исправилось. Sheets API снова отвечает: ключ работает.",
                      force=True, good=True)
    _api_failures = 0
    if current is not None:
        current.sheets = sheets
    _last_list, _last_list_at = sheets, dt.datetime.now(dt.UTC)
    return sheets


def candidates(sheets: list[SheetInfo], day: dt.date) -> list[SheetInfo]:
    """Кандидаты в порядке правдоподобия: сперва те, чьи числа ближе к дате."""
    order = parse_auxiliary("--sheets", {"candidates": {
        "titles": [(s.title, s.hidden) for s in sheets], "day": day.isoformat(),
    }})
    return [sheets[i] for i in order]


def read_sheet(downloaded: dict[str, str], gid: str | None, title: str) -> str:
    if gid is not None and gid in downloaded:
        return downloaded[gid]
    return gsheets.fetch_sheet_csv(gid=gid, title=title or None)


def resolve_window(
    start: dt.date, days: int, state_dir: pathlib.Path, deep: bool = False,
    *, downloaded: dict[str, str] | None = None, lost=(), missing=None,
) -> list[tuple[str, str | None]]:
    """Один поиск на всё окно, включая замену перенесённой недели."""
    if settings.sheet_gid:
        return [(f"gid {settings.sheet_gid}", settings.sheet_gid)]

    end = start + dt.timedelta(days=days - 1)
    index = SheetIndex(state_dir)
    selected, day = index.window(start, end, deep, lost, missing)
    if day is not None:
        try:
            result = gsheets.search_sheets(
                index, downloaded if downloaded is not None else {}, repairing=bool(lost),
                tabs=[asdict(tab) for tab in list_sheets()],
                selected=selected, day=day.isoformat(), until=end.isoformat(), deep=deep,
                limits=asdict(_candidate_limits()), today=_today().isoformat(),
                probed=dt.date.today().isoformat(),
            )
        except (SheetNotFound, httpx.HTTPError, OSError) as exc:
            if not selected or lost:
                raise
            log.info("следующий лист недоступен (%s), отдаём что есть", type(exc).__name__)
            return selected
        for date in result["misses"]:
            _remember_miss(state_dir, dt.date.fromisoformat(date))
        selected = [tuple(sheet) for sheet in result["selected"]]
    if not selected:
        raise SheetNotFound(f"не нашёл лист, покрывающий {start.isoformat()}")
    if lost:
        index.save()
    return selected


def _candidate_limits() -> Limits:
    """Пороги, по которым поиск узнаёт наш лист среди кандидатов.

    Узнаёт по заголовку групп — это отличает расписание групп от графиков.
    Объём здесь не спрашиваем: новый лист с одной-двумя датами иначе выйдет «не
    похожим на расписание», и поиск скажет «добраться не вышло». Объём судит
    разбор в обновлении — со своими порогами из настроек (WHENSCLASS_MIN_DATES)
    и с честным «нашёл всего 2 дня» в err.
    """
    return Limits(
        min_groups=settings.min_groups, min_dates=1, min_lessons=1,
        max_gap_days=settings.max_gap_days,
        max_days_ahead=settings.max_days_ahead,
    )


def resolve_for(
    day: dt.date, state_dir: pathlib.Path, deep: bool = False,
    *, downloaded: dict[str, str] | None = None,
) -> tuple[str, str | None]:
    """Один лист для утренней проверки."""
    return resolve_window(day, 1, state_dir, deep=deep, downloaded=downloaded)[0]


def _is_network(exc: Exception) -> bool:
    """Сеть или Google на минуту: обрыв, таймаут, ssh до exit, 429 и 5xx."""
    if isinstance(exc, httpx.HTTPStatusError):
        return exc.response.status_code == 429 or exc.response.status_code >= 500
    return isinstance(exc, (httpx.TransportError, OSError))
