"""Флаги `accept-next` и `college-editing` в каталоге состояния Refresher."""

from __future__ import annotations

import datetime as dt
import logging

log = logging.getLogger(__name__)

ACCEPT_NEXT_TTL = dt.timedelta(hours=2)
EDITING_TTL = dt.timedelta(hours=12)


class Levers:
    """Проверка и сброс флагов ручного управления."""

    def _accept_next(self) -> bool:
        """Ограничивает срок `accept-next` значением ACCEPT_NEXT_TTL.

        Просроченный файл не должен разрешать приём другого снимка без проверки.
        """
        try:
            age = dt.datetime.now().timestamp() - self._accept_path.stat().st_mtime
        except OSError:
            return False
        if age > ACCEPT_NEXT_TTL.total_seconds():
            log.warning("рычаг accept-next старше %s — не беру и стираю", ACCEPT_NEXT_TTL)
            self._accept_path.unlink(missing_ok=True)
            return False
        log.warning("рычаг accept-next: лист сверяется без прежнего снимка")
        return True

    def editing(self) -> bool:
        """Срок EDITING_TTL ограничивает действие `college-editing`, чтобы не скрыть сбои."""
        try:
            age = dt.datetime.now().timestamp() - self._editing_path.stat().st_mtime
        except OSError:
            return False
        if age > EDITING_TTL.total_seconds():
            log.warning("рычаг college-editing старше %s — стираю", EDITING_TTL)
            self._editing_path.unlink(missing_ok=True)
            return False
        return True

    def _accepted(self) -> None:
        """Подтверждение `accept-next` действует только до первого принятого листа."""
        if self._accepting:
            self._accepting = False
            self._lever_used = True
            try:
                self._accept_path.unlink(missing_ok=True)
            except OSError as exc:
                log.warning("рычаг accept-next не стёрся: %s", exc)
            log.warning("лист принят без сверки с прежним снимком (accept-next), рычаг снят")
