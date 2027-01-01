"""Состояние сбоя обновления и оповещения владельца.

Refresher сохраняет время начала и причину в failing.json для восстановления после перезапуска.
"""

from __future__ import annotations

import datetime as dt
import json
import logging

from ..storage.atomic import write_json
from . import alerts
from .clock import _zone

log = logging.getLogger(__name__)


class Failing:
    """Обработка сбоев обновления в `Refresher`."""

    def _init_failing(self) -> None:
        state_dir = self.state_dir
        self.status = "empty"          # empty | ok | stale
        # Считаем восстановление автоматическим только без ручного подтверждения и перезапуска.
        self._started = dt.datetime.now(dt.UTC)
        self._lever_used = False
        self.checked_at: dt.datetime | None = None
        # Время начала и причина сбоя сохраняются на диске.
        self._failing_path = state_dir / "failing.json"
        self.failing_since: dt.datetime | None = None
        self.last_error: str | None = None
        self._alerted = False
        # Если были только ошибки сети, статус и оповещение откладываются на FETCH_GRACE.
        self._fetch_only = True
        # Ограничение повторов при ошибке диска действует и после перезапуска.
        alerts.keep_in(state_dir / "alerts.json")
        self._load_failing()
        # Счётчик незавершённых обновлений сохраняется на диске. Он выявляет повторные
        # аварийные остановки во время разбора, например при превышении MemoryMax.
        self._running_path = state_dir / "refresh.running"

        try:
            self._crashes = int(self._running_path.read_text("utf-8").strip() or 0)
        except (OSError, ValueError):
            self._crashes = 0

    def _publish_refresh_status(self) -> None:
        try:
            write_json(self.state_dir / "refresh-status.json", {
                "status": self.status,
                "error": self.last_error if self.status != "ok" else None,
                "checked": self.checked_at.isoformat(timespec="seconds").replace("+00:00", "Z")
                if self.checked_at else None,
                "since": self.failing_since.isoformat(timespec="seconds").replace("+00:00", "Z")
                if self.failing_since else None,
            })
        except OSError as exc:
            log.warning("не удалось сохранить статус обновления: %s", exc)

    def _freeze(self) -> None:
        """Заморозка отключает запросы к таблице и даёт прежнему снимку статус stale."""
        self.checked_at = dt.datetime.now(dt.UTC)
        if self.failing_since is None:
            self.failing_since = self.checked_at
            log.warning("служба заморожена (WHENSCLASS_FREEZE) — в таблицу не хожу")
        self._fetch_only = False
        self.last_error = "заморожено владельцем: отдаётся прежнее расписание"
        self.status = self._visible_status()
        self._save_failing()

    def restore_status(self) -> None:
        """Восстанавливает видимый статус после перезапуска."""
        self.status = self._visible_status()

    def _visible_status(self, now: dt.datetime | None = None) -> str:
        if self.store.snapshot is None:
            return "empty"
        if self.failing_since is None:
            return "ok"
        now = now or dt.datetime.now(dt.UTC)
        if self._fetch_only and now - self.failing_since < FETCH_GRACE:
            # Кратковременные сетевые ошибки не меняют статус уже загруженного снимка.
            return "ok"
        return "stale"

    def _fail(self, message: str, kind: str = "error", public: str | None = None) -> None:
        now = dt.datetime.now(dt.UTC)
        first = self.failing_since is None
        if first:
            self.failing_since = now
            self._alerted = False
            self._fetch_only = True
        self._fetch_only = self._fetch_only and kind == "fetch"
        # Отсчёт начинается с первой подряд ошибки сети. Иначе один тайм-аут после
        # длительной ошибки формата мог бы вызвать ложную тревогу и изменить `err`.
        self._fetch_since = (self._fetch_since or now) if kind == "fetch" else None
        if kind != "fetch" or self._fetch_only:
            self.last_error = public or message
        self.status = self._visible_status(now)
        self._sheets = None
        log.error("%s (состояние: %s)", message, self.status)

        # О проблемах формата и поиска листа сообщаем сразу. Сетевой сбой может
        # исчезнуть при следующем обновлении, поэтому для него действует FETCH_GRACE.
        if kind != "fetch" or now - self._fetch_since >= FETCH_GRACE:
            sent = alerts.notify(
                kind,
                f"{message}. Состояние: {self.status}, "
                + ("отдаётся прежнее расписание." if self.status == "stale"
                   else "отдавать нечего.")
                + ("" if first else
                   f" Лежим с {self.failing_since.astimezone(_zone()):%d.%m %H:%M}."),
                force=not self._alerted,
            )
            if sent:
                self._alerted = True
        self._save_failing()

    def _recovered(self) -> None:
        """Сообщает о восстановлении и длительности сбоя, если о нём уже было оповещение."""
        # После успешного обновления режим правки таблицы больше не нужен.
        try:
            self._editing_path.unlink(missing_ok=True)
        except OSError as exc:
            log.warning("рычаг college-editing не стёрся: %s", exc)
        since = self.failing_since
        if since is None:
            return
        lying = dt.datetime.now(dt.UTC) - since
        if self._alerted:
            healed = not self._lever_used and since >= self._started
            alerts.notify(
                "recovered",
                ("Само исправилось. " if healed else "")
                + f"Расписание снова обновляется. Лежало {_lying(lying)}, "
                f"с {since.astimezone(_zone()):%d.%m %H:%M}.",
                force=True, good=True,
            )
        self._lever_used = False
        for kind in FAIL_KINDS:
            alerts.forget(kind)
        self.failing_since, self.last_error, self._alerted = None, None, False
        self._fetch_since = None
        self._fetch_only = True
        self._save_failing()

    def _save_failing(self) -> None:
        try:
            if self.failing_since is None:
                self._failing_path.unlink(missing_ok=True)
                return
            write_json(self._failing_path, {
                "since": self.failing_since.isoformat(),
                "error": self.last_error,
                "fetch_only": self._fetch_only,
                "alerted": self._alerted,
                "fetch_since": self._fetch_since.isoformat() if self._fetch_since else None,
            })
        except OSError as exc:
            log.warning("состояние сбоя не записалось: %s", exc)

    def _load_failing(self) -> None:
        # Время отправки каждого типа оповещений восстанавливается из alerts.json.
        self._fetch_since: dt.datetime | None = None
        try:
            data = json.loads(self._failing_path.read_text("utf-8"))
            self.failing_since = dt.datetime.fromisoformat(data["since"])
            self.last_error = data.get("error")
            self._alerted = bool(data.get("alerted"))
            # Старые файлы без признака — сбой не сетевой: показывать как был.
            self._fetch_only = bool(data.get("fetch_only", False))
            if data.get("fetch_since"):
                self._fetch_since = dt.datetime.fromisoformat(data["fetch_since"])
        except (OSError, ValueError, KeyError, TypeError):
            self.failing_since, self.last_error, self._alerted = None, None, False

    def _mark_running(self) -> None:
        try:
            self._running_path.write_text(str(self._crashes + 1), "utf-8")
        except OSError as exc:
            log.warning("отметка захода не записалась: %s", exc)

    def stopping(self) -> None:
        """Штатная остановка службы не учитывается как аварийное прерывание разбора."""
        try:
            if not self._running_path.exists():
                return
            if self._crashes:
                self._running_path.write_text(str(self._crashes), "utf-8")
            else:
                self._running_path.unlink(missing_ok=True)
        except OSError as exc:
            log.warning("отметка захода не снялась при остановке: %s", exc)

    def _clear_running(self) -> None:
        self._crashes = 0
        try:
            self._running_path.unlink(missing_ok=True)
        except OSError as exc:
            log.warning("отметка захода не снялась: %s", exc)


# Задержка перед оповещением о сетевом сбое и переходом в stale.
FETCH_GRACE = dt.timedelta(minutes=30)
# Сколько аварийных остановок подряд запускают оповещение.
CRASHES_TO_ALERT = 2
# При успешном обновлении сбрасываем все предупреждения о сбое.
FAIL_KINDS = ("format", "sheet", "fetch", "error", "closed", "crash")


def _lying(delta: dt.timedelta) -> str:
    """Длительность сбоя короче часа выводится в минутах."""
    minutes = int(delta.total_seconds() // 60)
    if minutes < 60:
        return f"{minutes} мин"
    return f"{minutes / 60:.1f} ч".replace(".", ",")
