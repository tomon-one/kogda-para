"""Оповещения владельца через ntfy при сбоях расписания.

При ошибке служба сохраняет предыдущий снимок, поэтому одного сообщения в журнале
недостаточно. Имя темы ntfy служит паролем. Без темы отправка отключена.
"""

from __future__ import annotations

import datetime as dt
import json
import logging
import pathlib
import time

import httpx

from ..config import settings
from ..storage.atomic import write_json

log = logging.getLogger(__name__)

# Продолжительный сбой не должен вызывать оповещение при каждом обновлении.
_QUIET_SECONDS = 6 * 60 * 60
# Срок хранения отметок об отправке учитывает месячный интервал для каникул.
_LONGEST_WINDOW = 45 * 24 * 60 * 60
_last_sent: dict[str, float] = {}
# Время отправки каждого вида оповещений хранится на диске для восстановления
# интервалов после перезапуска.
_sent_at: dict[str, dt.datetime] = {}
_state_path: pathlib.Path | None = None
# Разница снимков фиксирует событие только один раз. До подтверждения от ntfy
# храним время, текст и параметры для повторной отправки через `resend`.
_pending: dict[str, tuple[float, str, dict]] = {}
# Короткий тайм-аут ограничивает время удержания блокировки обновления в `_fail`.
_TIMEOUT = 10.0


def notify(
    kind: str,
    text: str,
    force: bool = False,
    good: bool = False,
    quiet: bool = False,
    window: float = _QUIET_SECONDS,
    retry: bool = False,
) -> bool:
    """Возвращает True после успешной отправки оповещения.

    По умолчанию для одного `kind` действует интервал шесть часов. `window` задаёт
    его в секундах, `force` позволяет отправить сообщение сразу. `good` означает
    восстановление, `quiet` — тихое сообщение с приоритетом 2. С `retry` неудачную
    отправку сможет повторить `resend`.
    """
    if not settings.ntfy_topic:
        log.debug("оповещения не настроены, пропускаю: %s", text)
        return False

    now = time.monotonic()
    last = _last_sent.get(kind)
    # После перезагрузки monotonic() может быть меньше интервала повтора.
    # Поэтому отсутствие отправки обозначается None, иначе первая тревога потеряется.
    if not force and last is not None and now - last < window:
        return False

    # Тема передаётся в JSON, чтобы она не попала в URL и исключения httpx.
    # Кириллица в теле запроса не требует кодирования заголовков.
    if retry:
        since = _pending.get(kind, (now,))[0]
        _pending[kind] = (since, text, {"force": force, "good": good, "quiet": quiet, "window": window})
    body = {
        "topic": settings.ntfy_topic,
        "title": "Когда пара?",
        "message": text if good or quiet else f"в нас проблема. {text}",
        "priority": 2 if quiet else 3 if good else 4,
        # Сирена обозначает только сбои.
        "tags": ["white_check_mark"] if good else ["information_source"] if quiet else ["rotating_light"],
    }
    try:
        with httpx.Client(timeout=_TIMEOUT, headers={"User-Agent": settings.user_agent}) as client:
            response = client.post(settings.ntfy_url, json=body)
        response.raise_for_status()
    except httpx.HTTPStatusError as exc:
        log.error("оповещение не ушло (%s): ответ %s", kind, exc.response.status_code)
        return False
    except Exception as exc:
        # Тип, а не текст: в тексте httpx приводит адрес запроса.
        log.error("оповещение не ушло (%s): %s", kind, type(exc).__name__)
        return False

    _pending.pop(kind, None)
    _last_sent[kind] = now
    _sent_at[kind] = dt.datetime.now(dt.UTC)
    _save()
    log.info("отправлено оповещение (%s)", kind)
    return True


def resend() -> None:
    """Повторяет неудачные отправки событий в течение шести часов с первой попытки."""
    for kind, (since, text, flags) in list(_pending.items()):
        if time.monotonic() - since >= _QUIET_SECONDS:
            del _pending[kind]
            log.error("оповещение (%s) так и не ушло, больше не повторяю", kind)
        else:
            notify(kind, text, retry=True, **flags)


def keep_in(path: pathlib.Path) -> None:
    """Задаёт путь к файлу отправок и восстанавливает интервалы между оповещениями."""
    global _state_path
    _state_path = path
    _sent_at.clear()
    try:
        data = json.loads(path.read_text("utf-8"))
    except (OSError, ValueError):
        return
    for kind, at in (data if isinstance(data, dict) else {}).items():
        try:
            remember(kind, dt.datetime.fromisoformat(at))
        except (TypeError, ValueError):
            continue


def sent_recently(kind: str) -> bool:
    """Проверяет, действует ли ещё ограничение на повтор для данного вида оповещений."""
    last = _last_sent.get(kind)
    return last is not None and time.monotonic() - last < _QUIET_SECONDS


def _save() -> None:
    if _state_path is None:
        return
    data = {kind: _sent_at[kind].isoformat() for kind in _last_sent if kind in _sent_at}
    try:
        write_json(_state_path, data)
    except OSError as exc:
        log.warning("окна тишины не записались: %s", exc)


def remember(kind: str, at: dt.datetime) -> None:
    """Восстанавливает время отправки `at` из alerts.json.

    Так перезапуск во время сбоя не вызывает повторную тревогу.
    """
    ago = (dt.datetime.now(dt.UTC) - at).total_seconds()
    if 0 <= ago < _LONGEST_WINDOW:
        _last_sent[kind] = time.monotonic() - ago
        _sent_at[kind] = at


def forget(kind: str) -> None:
    """Сбрасывает интервал после восстановления, чтобы сообщить о следующем сбое сразу."""
    _pending.pop(kind, None)
    if _last_sent.pop(kind, None) is not None:
        _sent_at.pop(kind, None)
        _save()
