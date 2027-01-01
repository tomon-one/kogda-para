"""Оповещения владельца и подписчиков после принятия нового снимка."""

from __future__ import annotations

import datetime as dt
import logging

from ..config import settings
from . import alerts
from .bells import own_bells

log = logging.getLogger(__name__)

# Как часто напоминать о тех же непрочитанных днях; о новых — сразу.
UNREAD_REMIND_SECONDS = 24 * 60 * 60


class Telling:
    """Оповещения, которые отправляет `Refresher`."""

    def _tell_unread(self, old, snapshot, today: dt.date) -> None:
        """Сообщает о новых непрочитанных днях и полном восстановлении с сегодняшней даты."""
        quiet = settings.quiet_groups
        was = {(gid, day) for gid, day in old.unread_from(today) if gid not in quiet} if old else set()
        now = {(gid, day) for gid, day in snapshot.unread_from(today) if gid not in quiet}
        if now:
            fresh = now - was
            alerts.notify(
                "unread",
                "Лист принят, но не прочитаны дни: " + snapshot.unread_summary(fresh or now)
                + ". Там отдаётся прежнее, а где его нет — день с пометкой «не прочитан»; "
                "старые версии приложения видят сбой. Присмотреться (руководство по "
                "серверу, «Когда что-то не так»).",
                force=bool(fresh),
                # Для прежнего набора непрочитанных дней достаточно одного напоминания в сутки.
                window=UNREAD_REMIND_SECONDS,
            )
        elif was:
            alerts.forget("unread")
            alerts.notify("unread-ok", "Непрочитанных дней на сегодня и вперёд больше нет.", force=True, good=True)

    def _tell_emptied(self, emptied: list[tuple[str, dt.date, int]]) -> None:
        """Сообщает владельцу об исчезновении всех будущих пар группы."""
        if not emptied:
            return
        names = ", ".join(f"{name} с {first:%d.%m} ({n} дн.)" for name, first, n in emptied[:3])
        more = f" и ещё {len(emptied) - 3}" if len(emptied) > 3 else ""
        alerts.notify(
            "emptied",
            f"Лист принят, но у групп пропали все пары на будущее: {names}{more}. Колонку "
            "стёрли или группу убрали? Пока это так, у них пустые дни без пометки. "
            "Присмотреться (руководство по серверу, «Когда что-то не так»).",
            force=True, retry=True,
        )

    def _tell_bells(self, old, snapshot) -> None:
        """Сообщает о появлении или изменении особого расписания звонков."""
        def own(snap) -> dict:
            return {
                day: grid for day in (snap.bells if snap else {})
                if (grid := own_bells(snap, day))
            }

        was, now = own(old), own(snapshot)
        fresh = sorted(day for day, grid in now.items() if was.get(day) != grid)
        if fresh:
            day = fresh[0]
            spans = ", ".join(f"{n} — {a}–{b}" for n, (a, b) in sorted(now[day].items()))
            more = f" и ещё {len(fresh) - 1} дн." if len(fresh) > 1 else ""
            alerts.notify(
                "bells",
                f"В листе у {day:%d.%m} свои звонки: {spans}{more}. Отдаются у этого дня "
                "вместо обычных.",
                force=True, quiet=True, retry=True,
            )

    def _announce(self, before, snapshot, teachers, today: dt.date) -> None:
        """Ошибка рассылки не должна отменять успешное обновление расписания."""
        if self.on_update is None:
            return
        try:
            self.on_update(before[0], before[1], snapshot, teachers, today)
        except Exception:
            log.exception("уведомления об изменениях не посчитались")
