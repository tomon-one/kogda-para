"""Часы колледжа и отсчёт времени на обновление."""

from __future__ import annotations

import datetime as dt
import zoneinfo
from contextlib import contextmanager
from contextvars import ContextVar
from time import monotonic

from ..config import settings

# В пятиминутный промежуток между проверками должен поместиться и повтор.
REFRESH_SECONDS = 120
_deadline = ContextVar[float | None]("refresh_deadline", default=None)


class RefreshTimeout(Exception):
    """Время вышло у всего захода, продолжать поиск по другим листам нельзя."""


@contextmanager
def refresh_budget():
    # Слежка за книгой может запустить обновление внутри того же захода.
    if _deadline.get() is not None:
        yield
        return
    token = _deadline.set(monotonic() + REFRESH_SECONDS)
    try:
        yield
    finally:
        _deadline.reset(token)


def remaining(limit: float = REFRESH_SECONDS) -> float:
    deadline = _deadline.get()
    if deadline is None:
        return limit
    left = deadline - monotonic()
    if left <= 0:
        raise RefreshTimeout(f"за {REFRESH_SECONDS} с не успели проверить расписание")
    return min(limit, left)


def _today() -> dt.date:
    """Сегодня по часовому поясу колледжа, а не по поясу машины.

    С date.today() на сервере в UTC утренняя переиндексация в 06:00 по
    Новосибирску считала бы вчерашнюю дату и искала лист на вчера.
    """
    return dt.datetime.now(zoneinfo.ZoneInfo(settings.timezone)).date()


def _zone() -> zoneinfo.ZoneInfo:
    return zoneinfo.ZoneInfo(settings.timezone)
