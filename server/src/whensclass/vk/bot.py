"""Бот ВКонтакте: Long Poll в отдельном потоке службы.

Отвечает на сообщения сообщества расписанием. Для уточнений временно
хранит только список вариантов под ключом, вычисленным из id и случайного
секрета процесса. Исходный id ВК не сохраняется.

Токен сообщества лежит только в настройках (`settings.vk_token`): он уходит в
параметры запросов VK, поэтому ни один URL и ни одно исключение не попадают в
журнал целиком — только имя метода и код ошибки.
"""

from __future__ import annotations

import contextlib
import datetime as dt
import hmac
import logging
import secrets
import threading
import time
from collections.abc import Callable, Mapping
from pathlib import Path

import httpx

from ..api.payloads import teacher_answer
from ..config import settings
from ..domain.teachers import same_person, teacher_id
from ..service.bells import BELLS
from ..service.clock import _zone
from ..service.notice import read_notice
from ..service.retakes import RetakesSource
from ..service.rooms import room_of
from .keyboard import _button, _keyboard, _keyboard_json, _rooms_keyboard
from .render import (
    UPCOMING_DAYS,
    Lookup,
    find_group,
    is_subgroup_choice,
    normalize,
    payload_text,
    reply_text,
)
from .sections import ROOM_HELP, retake_text, room_text, rooms_overview

log = logging.getLogger(__name__)

# Версия API VK во всех обращениях.
API_VERSION = "5.199"
# Пауза ожидания событий в Long Poll, секунд.
WAIT = 25
# Пауза между обходами после сетевого сбоя: растёт, но не бесконечно.
BACKOFF_START = 5.0
BACKOFF_MAX = 30.0
# «Слишком много запросов» — подождать секунду и повторить один раз.
TOO_MANY_REQUESTS = 6
CHOICE_TTL = 120
MAX_PENDING_CHOICES = 256
QUERY_KINDS = {
    "преподаватель": "teacher", "преподаватели": "teacher",
    "аудитория": "room", "аудитории": "room", "кабинет": "room",
    "пересдачи": "retakes", "пересдача": "retakes",
}


def _valid_ts(value: object) -> bool:
    return (isinstance(value, str) and bool(value)) or type(value) is int


class VkError(Exception):
    """Ошибка обращения к VK без адреса и токена в тексте.

    `method` — имя метода («groups.getLongPollServer», «longPoll»,
    «messages.send»), `code` — error_code VK (None у сетевых сбоев),
    `message` — краткая причина без токена.
    """

    def __init__(self, method: str, code: int | None, message: str, *, retryable: bool = False):
        super().__init__(message)
        self.method = method
        self.code = code
        self.retryable = retryable

    def __str__(self) -> str:
        if self.code is None:
            return f"{self.method}: {self.args[0]}"
        return f"{self.method}: {self.code} {self.args[0]}"


class VkBot:
    """Один Long Poll-обход за другим, пока не поставлен `stop`."""

    def __init__(
        self, store, stop: threading.Event | None = None, *,
        calendar_states: Callable[[str], Mapping[str, str]] | None = None,
        notice_dir: Path | None = None,
        retakes: RetakesSource | None = None,
    ):
        self.store = store
        self.calendar_states = calendar_states
        self.notice_dir = notice_dir
        self.retakes = retakes
        self.stop = stop or threading.Event()
        self._token = settings.vk_token
        self._group_id = settings.vk_group_id
        self._server: str | None = None
        self._key: str | None = None
        self._ts: str | None = None
        self._poll_ready = False
        self._counter = 0
        self._choice_secret = secrets.token_bytes(32)
        self._pending_choices: dict[bytes, tuple[float, str, set[str]]] = {}
        self._backoff = BACKOFF_START
        self._client = httpx.Client(
            timeout=settings.http_timeout, headers={"User-Agent": settings.user_agent}
        )
        self._thread = threading.Thread(target=self._run, name="vk-bot", daemon=True)

    def start(self) -> None:
        self._thread.start()

    def shutdown(self) -> None:
        """Ставит `stop`, закрывает клиент и ждёт выхода потока."""
        self.stop.set()
        with contextlib.suppress(Exception):
            self._client.close()
        self._thread.join(timeout=WAIT + 5)

    # --- цикл -----------------------------------------------------------------

    def _run(self) -> None:
        while not self.stop.is_set():
            try:
                self._step()
                self._backoff = BACKOFF_START
            except VkError as exc:
                log.warning("бот ВК: %s", exc)
                self._pause()
            except Exception as exc:  # обход не должен уронить службу
                log.error("бот ВК: обход упал (%s)", type(exc).__name__)
                self._pause()

    def _pause(self) -> None:
        """Ждёт с растущей паузой; `stop` будит сразу."""
        self.stop.wait(self._backoff)
        self._backoff = min(self._backoff * 2, BACKOFF_MAX)

    def _step(self) -> None:
        now = time.monotonic()
        while self._pending_choices:
            oldest = next(iter(self._pending_choices))
            if self._pending_choices[oldest][0] > now:
                break
            del self._pending_choices[oldest]
        if self._ts is None:
            self._get_long_poll_server()
        self._long_poll()

    def _get_long_poll_server(self) -> None:
        data = self._call("groups.getLongPollServer", {
            "group_id": self._group_id,
            "v": API_VERSION,
        })
        response = data.get("response")
        if not isinstance(response, dict):
            raise VkError("groups.getLongPollServer", None, "нет server/key/ts")
        server, key, ts = response.get("server"), response.get("key"), response.get("ts")
        if not all(isinstance(value, str) and value for value in (server, key)) or not _valid_ts(ts):
            raise VkError("groups.getLongPollServer", None, "нет server/key/ts")
        self._server, self._key, self._ts = server, key, str(ts)
        self._poll_ready = False

    def _long_poll(self) -> None:
        try:
            response = self._client.get(
                self._server,
                params={
                    "act": "a_check",
                    "key": self._key,
                    "ts": self._ts,
                    "wait": WAIT,
                    "mode": 2,
                    "version": 3,
                },
            )
            response.raise_for_status()
            data = response.json()
        except (httpx.HTTPError, ValueError) as exc:
            # Сеть или не-JSON: текст исключения может держать адрес — не в журнал.
            raise VkError("longPoll", None, type(exc).__name__) from None
        if not isinstance(data, dict):
            raise VkError("longPoll", None, f"не-JSON ответ, статус {response.status_code}")

        failed = data.get("failed")
        if failed == 1:
            ts = data.get("ts")
            if not _valid_ts(ts):
                raise VkError("longPoll", None, "нет ts")
            self._ts = str(ts)
            log.warning("бот ВК: Long Poll пропустил устаревшие события")
            return
        if failed:
            # 2 — ключ просрочен, 3 — сервер потерян: сервер берём заново.
            self._ts = None
            raise VkError("longPoll", None, "нужен новый сеанс")
        ts = data.get("ts")
        updates = data.get("updates", [])
        if not _valid_ts(ts) or not isinstance(updates, list):
            raise VkError("longPoll", None, "нет ts или списка обновлений")
        self._ts = str(ts)
        if not self._poll_ready:
            log.info("бот ВК: Long Poll отвечает")
            self._poll_ready = True
        if updates:
            log.info("бот ВК: событий Long Poll %d", len(updates))
        for update in updates:
            if self.stop.is_set():
                break
            try:
                self._handle(update)
            except Exception as exc:
                log.warning("бот ВК: одно событие пропущено (%s)", type(exc).__name__)

    # --- сообщения ------------------------------------------------------------

    def _handle(self, update) -> None:
        if not isinstance(update, dict) or update.get("type") != "message_new":
            return
        obj = update.get("object")
        message = obj.get("message") if isinstance(obj, dict) else None
        if not isinstance(message, dict):
            return
        text = message.get("text")
        from_id = message.get("from_id")
        if type(from_id) is not int or from_id <= 0:
            return
        button = _button(message.get("payload"))
        if button is None and (not isinstance(text, str) or not text.strip()):
            return

        key = hmac.digest(self._choice_secret, str(from_id).encode("ascii"), "sha256")
        pending = self._pending_choices.get(key)
        if pending and pending[0] <= time.monotonic():
            del self._pending_choices[key]
            pending = None
        if button:
            kind, view, subject = button
        else:
            fields = text.split(maxsplit=1)
            kind = QUERY_KINDS.get(fields[0].casefold(), "group")
            view = "both"
            subject = text if kind == "group" else fields[1] if len(fields) == 2 else ""
        if pending and (button or kind not in {"group", pending[1]}):
            del self._pending_choices[key]
            pending = None

        now = dt.datetime.now(_zone())
        notice_data = read_notice(self.notice_dir, now) if self.notice_dir else None
        notice = notice_data["text"] if notice_data else None
        retakes = self.retakes.payload if self.retakes else None
        if kind == "retakes":
            self._send(from_id, retake_text(retakes, now.date(), notice, query=subject), None)
            return
        if view == "teachers":
            self._send(from_id, "Напишите фамилию или часть имени преподавателя.",
                       _keyboard(subject, kind))
            return

        typed_group = kind == "group" and not button
        snapshot, generated, teachers = self.store.read_view(
            include_teachers=kind == "teacher" or typed_group,
        )
        if snapshot is None:
            self._send(from_id, "Расписание ещё не загружено.")
            return
        generated = generated or now
        lookup = None
        matches = None
        if not button and pending and kind in {"group", pending[1]}:
            _, preferred_kind, candidates = pending
            if preferred_kind == "group":
                narrowed = find_group(snapshot, subject, candidates)
                if narrowed.kind != "help":
                    lookup = narrowed
                elif is_subgroup_choice(subject):
                    self._send(from_id, "Такой подгруппы среди предложенных нет. Уточните номер.")
                    return
            elif teachers is not None:
                matches = self._teacher_matches(teachers, subject, candidates) or None
                if matches:
                    kind = "teacher"
        if kind == "group" and typed_group and lookup is None:
            lookup = find_group(snapshot, subject)
        if kind == "group" and lookup is not None and lookup.kind == "help" and teachers is not None:
            matches = self._teacher_matches(teachers, subject)
            if matches:
                kind = "teacher"

        if kind == "rooms" or view == "rooms" or (kind == "room" and not subject):
            day = now.date() + dt.timedelta(days=view == "tomorrow")
            slot = ""
            if kind == "rooms" and view == "rooms":
                date_text, _, slot = subject.partition("/")
                try:
                    day = dt.date.fromisoformat(date_text)
                except ValueError:
                    day = now.date()
            reply, day, bells = rooms_overview(
                snapshot, now, day, slot, notice, next_if_missing=(kind != "rooms"),
            )
            self._send(from_id, reply, _rooms_keyboard(day, bells))
        elif kind == "room":
            if (place := room_of(subject)) is None:
                self._send(from_id, ROOM_HELP, None)
                return
            building, room = place
            day = now.date() + dt.timedelta(days=view == "tomorrow")
            self._send(
                from_id, room_text(snapshot, building, room, day, now.date(), notice),
                _keyboard(room, kind),
            )
        elif kind == "teacher":
            if teachers is None or not subject:
                self._send(from_id, "Напишите фамилию или часть имени преподавателя.", None)
                return
            tid = subject
            if not button:
                if matches is None:
                    matches = self._teacher_matches(teachers, subject)
                if len(matches) != 1:
                    if 1 < len(matches) <= 10:
                        choices = sorted((teachers.names[item], item) for item in matches)
                        names = "\n".join(f"· {name}" for name, _ in choices)
                        self._offer_choices(from_id, key, kind,
                                            "Уточните имя преподавателя:\n" + names, choices)
                    else:
                        reply = ("Найдено слишком много преподавателей — напишите точнее."
                                 if matches else "Преподаватель не найден. Проверьте фамилию.")
                        self._send(from_id, reply, None)
                    return
                tid = matches[0]
            body = teacher_answer(
                snapshot, teachers, self.store.known_teacher, tid, now.date(),
                UPCOMING_DAYS if view == "exams" else 2, generated, bells=BELLS, today=now.date(),
            )
            if body is None:
                self._send(from_id, "Преподаватель не найден. Напишите фамилию заново.", None)
                return
            self._pending_choices.pop(key, None)
            if view == "retakes":
                reply = retake_text(
                    retakes, now.date(), notice, teacher_id=body["g"], teacher_name=body["gn"],
                )
            else:
                reply = payload_text(body, now, view, notice)
            self._send(from_id, reply, _keyboard(body["g"], kind))
        else:
            if button:
                group = next((item for item in snapshot.groups if item.id == subject), None)
                lookup = Lookup("group", group=group)
            group = lookup.group
            if group and view == "retakes":
                reply = retake_text(retakes, now.date(), notice)
            else:
                calendar = self.calendar_states(group.id) if group and self.calendar_states else None
                reply = reply_text(
                    snapshot, lookup, generated, now, view=view, calendar=calendar, notice=notice,
                )
            if lookup.kind == "ambiguous":
                self._offer_choices(from_id, key, kind, reply,
                                    [(item.name, item.id) for item in lookup.choices])
            else:
                if group or lookup.kind == "many":
                    self._pending_choices.pop(key, None)
                self._send(from_id, reply, _keyboard(group.id) if group else None)

    def _offer_choices(
        self, peer_id: int, key: bytes, kind: str, reply: str, choices: list[tuple[str, str]],
    ) -> None:
        self._pending_choices.pop(key, None)
        if len(self._pending_choices) >= MAX_PENDING_CHOICES:
            del self._pending_choices[next(iter(self._pending_choices))]
        self._pending_choices[key] = (
            time.monotonic() + CHOICE_TTL, kind, {subject for _, subject in choices},
        )
        buttons = [("both", name if len(name) <= 40 else name[:39] + "…", subject)
                   for name, subject in choices]
        self._send(peer_id, reply, _keyboard_json(kind, [
            buttons[i:i + 2] for i in range(0, len(buttons), 2)
        ]))

    @staticmethod
    def _teacher_matches(teachers, subject: str, candidates: set[str] | None = None) -> list[str]:
        names = {tid: name for tid, name in teachers.names.items()
                 if candidates is None or tid in candidates}
        candidate = teacher_id(subject)
        candidate = teachers.aliases.get(candidate, candidate)
        if candidate in names:
            return [candidate]
        if (match := same_person(teachers, subject)) in names:
            return [match]
        key = normalize(subject)
        return [tid for tid, name in names.items() if key and key in normalize(name)]

    def _send(self, peer_id: int, message: str, keyboard: str | None = None) -> None:
        params = {
            "peer_id": peer_id,
            "message": message,
            "random_id": self._random_id(),
            "v": API_VERSION,
        }
        if keyboard:
            params["keyboard"] = keyboard
        for attempt in (0, 1):
            if self.stop.is_set():
                return
            try:
                result = self._call("messages.send", params)
                if type(result.get("response")) is not int or result["response"] <= 0:
                    log.warning("бот ВК: messages.send не подтвердил отправку")
                else:
                    log.info("бот ВК: messages.send подтвердил отправку")
                return
            except VkError as exc:
                if attempt == 0 and (exc.retryable or exc.code == TOO_MANY_REQUESTS):
                    if self.stop.wait(1):
                        return
                    continue
                log.error("бот ВК: %s", exc)
                return

    def _random_id(self) -> int:
        self._counter += 1
        # VK ждёт random_id в пределах 32-битного знакового: больше — отказ.
        return (int(time.time() * 1000) + self._counter) % (2**31)

    # --- HTTP -----------------------------------------------------------------

    def _call(self, method: str, params: dict) -> dict:
        """Обращение к методу VK; ошибка — без адреса и токена.

        Токен добавляется сюда, а не в строку вызова: он не нужен вызывающему
        и не должен мелькнуть в его коде. Тело, а не строка адреса — так токен
        не попадает в адрес запроса.
        """
        params = {**params, "access_token": self._token}
        try:
            response = self._client.post(
                f"https://api.vk.com/method/{method}", data=params
            )
        except httpx.HTTPError as exc:
            retryable = isinstance(exc, (httpx.ConnectError, httpx.ConnectTimeout))
            raise VkError(method, None, type(exc).__name__, retryable=retryable) from None
        if not response.is_success:
            status = response.status_code
            raise VkError(method, None, f"HTTP {status}", retryable=status == 429 or status >= 500)
        try:
            data = response.json()
        except ValueError:
            raise VkError(method, None, f"не-JSON, статус {response.status_code}") from None
        if not isinstance(data, dict):
            raise VkError(method, None, f"не-JSON ответ, статус {response.status_code}")
        if "error" in data:
            error = data["error"]
            code = error.get("error_code") if isinstance(error, dict) else None
            raise VkError(method, code if type(code) is int else None, "отказ VK")
        return data
