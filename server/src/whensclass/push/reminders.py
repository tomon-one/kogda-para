"""Планирование и обновление напоминаний сайта о парах."""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import logging
import zoneinfo

from ..config import settings
from ..storage.atomic import write_json
from . import changes, digest
from .delivery import Job
from .labels import _cancelled
from .messages import MAX_LINE, MAX_PAYLOAD, message
from .quiet import quiet_hours

log = logging.getLogger(__name__)

# Напоминания, чья минута пропущена (перезапуск, выкладка), догоняются, пока
# пара не началась; после перезапуска — за столько минут назад.
CATCH_UP_MINUTES = 10


class Reminders:
    def remind(self, snapshot, teachers, now: dt.datetime | None = None, fresh: bool = True) -> None:
        """Раз в минуту: кому пора напомнить о паре.

        Шлётся всё, чья минута пришлась на время с прошлого запуска (после
        перезапуска — за CATCH_UP_MINUTES), пока пара не началась: выкладка в
        минуту напоминания не должна его терять. При заморозке — молчит: снимок
        заведомо чужой.
        """
        if not self.enabled or snapshot is None:
            return
        zone = zoneinfo.ZoneInfo(settings.timezone)
        now = (now or dt.datetime.now(zone)).replace(tzinfo=None, second=0, microsecond=0)
        today = now.date()
        self._check(snapshot, teachers, today, fresh)
        if settings.freeze:
            return
        if self._held and not quiet_hours(now):
            self._release(today)
        since = self._last_remind
        if since is None or since.date() != today or since >= now:
            since = now - dt.timedelta(minutes=CATCH_UP_MINUTES)
        if self._reminded_day != today.isoformat():
            self._reminded = set()
            self._reminded_day = today.isoformat()
        subs = [s for s in self._snapshot_subs() if s.get("remind") and not s.get("gone")]
        payload_for = self._payload_for(snapshot, teachers, today)
        plans: dict[tuple[str, str, int], list[dict]] = {}
        jobs = []
        for sub in subs:
            key = (sub["kind"], sub["id"], sub["remind"])
            if key not in plans:
                payload = payload_for(key[:2])
                plans[key] = changes.reminders(payload, key[2], today) if payload else []
            for alarm in plans[key]:
                if not since < alarm["at"] <= now or alarm["start"] <= now:
                    continue
                mark = (_mark(sub["endpoint"]), alarm["number"])
                if mark in self._reminded:
                    continue
                self._reminded.add(mark)
                start = alarm["start"].replace(tzinfo=zone).timestamp()
                end = alarm["end"].replace(tzinfo=zone).timestamp()
                jobs.append(Job(
                    sub,
                    _reminder(sub, alarm, int(start * 1000), int(end * 1000)),
                    max(60, int((alarm["start"] - now).total_seconds())),
                    deadline=start,
                ))
        if jobs:
            log.info("напоминания о паре: %d", len(jobs))
            self._save_reminded()
            self._dispatch(jobs)
        self._digest(payload_for, self._snapshot_subs(), now, since, today)
        # При отказе очереди следующая минута повторит окно; отметки сохраняют уже поставленное.
        self._last_remind = now

    def _rewrite_reminders(self, before, after, today: dt.date) -> None:
        """Ушедшее сегодня напоминание о паре, которую потом отменили или
        перенесли, — переписать, как приложение переписывает своё.

        Строка об изменении (sw.js) закрывает прежнее напоминание, но правка
        только времени окончания такой строки не даёт. Молча снять уведомление
        браузер не даёт: на его месте встаёт новое.
        """
        now = self.clock().replace(tzinfo=None)
        with self._lock:
            reminded = set(self._reminded) if self._reminded_day == today.isoformat() else set()
        if not reminded:
            return
        subs = [s for s in self._snapshot_subs() if s.get("remind") and not s.get("gone")]
        zone = zoneinfo.ZoneInfo(settings.timezone)

        def ms(moment: dt.datetime) -> int:
            return int(moment.replace(tzinfo=zone).timestamp() * 1000)

        plans: dict[tuple[str, str, int], tuple[dict, dict, dict] | None] = {}
        jobs = []
        for sub in subs:
            mark = _mark(sub["endpoint"])
            numbers = sorted(n for h, n in reminded if h == mark)
            if not numbers:
                continue
            key = (sub["kind"], sub["id"], sub["remind"])
            if key not in plans:
                try:
                    old = before(key[:2])
                    new = after(key[:2])
                except Exception:
                    log.exception("напоминания для %s не пересчитались", key[0])
                    old = new = None
                if old is None or new is None:
                    plans[key] = None
                else:
                    day = next((d for d in new.get("days", []) if d["d"] == today.isoformat()), {"l": []})
                    plans[key] = (
                        {a["number"]: a for a in changes.reminders(old, key[2], today)},
                        {a["number"]: a for a in changes.reminders(new, key[2], today)},
                        # Номера, где пара осталась: напоминание о ней могло
                        # не попасть в план из-за соседней пары, но пара есть.
                        {x["n"] for x in day["l"] if not _cancelled(x)},
                    )
            plan = plans[key]
            if plan is None:
                continue
            was, now_plan, standing = plan
            for number in numbers:
                old_alarm = was.get(number)
                if old_alarm is None:
                    continue
                fresh = now_plan.get(number)
                old_end = old_alarm["end"]
                if fresh is not None:
                    same_content = all(fresh.get(f) == old_alarm.get(f) for f in ("title", "text", "join"))
                    end = fresh["end"]
                    if same_content and end == old_end:
                        continue
                    if sub.get("changes") and not same_content:
                        continue
                    if end > now:
                        deadline = end
                        data = _reminder(sub, fresh, ms(fresh["start"]), ms(end))
                    elif old_end > now:
                        # До прежнего конца ещё может висеть уведомление с кнопкой «Войти».
                        deadline = old_end
                        data = message(sub, "lesson", f"Пара закончилась — {fresh['subject']}"[:MAX_LINE],
                                       f"До {end:%H:%M}, {number} пара", {"end": ms(end), "n": number})
                    else:
                        continue
                elif number in standing or sub.get("changes") or old_end <= now:
                    continue
                else:
                    deadline = old_end
                    data = message(sub, "lesson", f"Пару отменили — {old_alarm['subject']}"[:MAX_LINE],
                                   f"{old_alarm['start']:%H:%M}, {number} пара",
                                   {"end": ms(old_end), "n": number})
                jobs.append(Job(sub, data, max(60, int((deadline - now).total_seconds())),
                                deadline=ms(deadline) / 1000))
        if jobs:
            log.info("напоминания переписаны: %d", len(jobs))
            self._dispatch(jobs)

    def _load_reminded(self) -> None:
        try:
            data = json.loads(self._reminded_path.read_text("utf-8"))
            self._reminded_day = str(data["day"])
            self._reminded = {(str(h), int(n)) for h, n in data["marks"]}
        except (OSError, ValueError, KeyError, TypeError):
            self._reminded, self._reminded_day = set(), None

    def _save_reminded(self) -> None:
        try:
            write_json(self._reminded_path,
                       {"day": self._reminded_day, "marks": sorted(self._reminded)})
        except OSError as exc:
            log.warning("отметки напоминаний не записались: %s", exc)

    def _load_digest(self) -> None:
        try:
            data = json.loads(self._digest_path.read_text("utf-8"))
            marks = data.get("marks", []) if isinstance(data, dict) else []
            self._digest_sent = {str(mark) for mark in marks}
        except (OSError, ValueError, TypeError):
            self._digest_sent = set()

    def _save_digest(self) -> None:
        try:
            write_json(self._digest_path, {"marks": sorted(self._digest_sent)})
        except OSError as exc:
            log.warning("отметки вечерней сводки не записались: %s", exc)

    def _digest(self, payload_for, subs, now: dt.datetime, since: dt.datetime,
                today: dt.date) -> None:
        """Вечерняя сводка: у кого её минута пришлась на время с прошлого
        запуска (после перезапуска — тоже) и у кого ещё нет отметки за
        завтрашний день. Готовое — только когда день прочитан и пары есть."""
        wanted = [s for s in subs if s.get("digest") and not s.get("gone")]
        if not wanted:
            return
        one_day = dt.timedelta(days=1)
        payloads: dict[tuple[str, str], dict | None] = {}
        jobs = []
        for sub in wanted:
            minutes = sub["digest"]
            moment = dt.datetime.combine(today, dt.time(minutes // 60, minutes % 60))
            if moment > now:
                moment -= one_day
            if not since < moment <= now or not digest.evening(moment.date()):
                continue
            day = moment.date() + one_day
            mark = day.isoformat() + "|" + _mark(sub["endpoint"])
            if mark in self._digest_sent:
                continue
            key = (sub["kind"], sub["id"])
            if key not in payloads:
                try:
                    payloads[key] = payload_for(key)
                except Exception:
                    log.exception("вечерняя сводка для %s не посчиталась", key[0])
                    payloads[key] = None
            pair = digest.text(payloads[key], day, is_today=day == today)
            if pair is None:
                continue
            title, body = pair
            jobs.append((mark, Job(sub, message(sub, "digest", title, body,
                                               {"day": day.isoformat()}), 12 * 3600)))
        if jobs:
            log.info("вечерняя сводка: %d", len(jobs))
            sent = set()
            try:
                for mark, job in jobs:
                    self._dispatch([job])
                    sent.add(mark)
            finally:
                if sent:
                    keep = today.isoformat() + "|"
                    self._digest_sent = {m for m in self._digest_sent if m >= keep} | sent
                    self._save_digest()


def _reminder(sub: dict, alarm: dict, start: int, end: int) -> dict:
    """Напоминание, которое влезает в сообщение: больше MAX_PAYLOAD служба
    рассылки не примет, и напоминание молча не пришло бы никому. Сначала
    уходит «Войти» (длинная ссылка), потом строки короче."""
    join = {"join": alarm["join"]} if alarm.get("join") else {}
    for cut, extra in ((MAX_LINE, join), (MAX_LINE, {}), (100, {}), (40, {})):
        data = message(sub, "lesson", alarm["title"][:cut], alarm["text"][:cut], {
            "subject": alarm["subject"][:cut], "start": start, "end": end,
            "n": alarm["number"], **extra,
        })
        if len(json.dumps(data, ensure_ascii=False).encode("utf-8")) <= MAX_PAYLOAD:
            break
    return data


def _mark(endpoint: str) -> str:
    """Отметка напоминания на диске — хеш адреса, а не сам адрес: он секретен."""
    return hashlib.sha256(endpoint.encode("utf-8")).hexdigest()[:16]
