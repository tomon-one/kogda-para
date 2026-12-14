"""Хранение разобранного расписания.

Держим снимок в памяти и его копию на диске: после перезапуска сервиса
телефоны не должны остаться без расписания, пока не отработает первый обход
таблицы. Предыдущая копия хранится рядом — на случай отката.
"""

from __future__ import annotations

import datetime as dt
import json
import logging
import pathlib
import threading

from ..domain.models import GroupRef, Lesson, SheetPlace, Snapshot
from ..domain.teachers import TeacherIndex, build_index
from ..service.clock import _today, _zone
from .atomic import write_json

log = logging.getLogger(__name__)


# Сколько помнить преподавателя, у которого пропали пары. Преподаватель в
# отпуске или без часов на этой неделе — не «исчезнувший»: на 404 приложение
# скажет «Вас больше нет в таблице, выберите заново», хотя и в списке для
# перевыбора его нет. Через два месяца без единой пары — уже 404.
SEEN_KEEP_DAYS = 60


class SnapshotStore:
    def __init__(self, state_dir: pathlib.Path):
        self.path = state_dir / "snapshot.json"
        self.previous = state_dir / "snapshot.prev.json"
        self.seen_path = state_dir / "teachers_seen.json"
        self._seen: dict[str, dict] | None = None
        self._lock = threading.RLock()  # повторный: put зовёт teachers под ним
        self._snapshot: Snapshot | None = None
        self._generated: dt.datetime | None = None
        self._teachers: TeacherIndex | None = None

    @property
    def snapshot(self) -> Snapshot | None:
        return self._snapshot

    @property
    def generated(self) -> dt.datetime | None:
        return self._generated

    def read_view(
        self, include_teachers: bool = False,
    ) -> tuple[Snapshot | None, dt.datetime | None, TeacherIndex | None]:
        """Снимок, версия и индекс относятся к одному обновлению."""
        with self._lock:
            return self._snapshot, self._generated, self.teachers if include_teachers else None

    @property
    def teachers(self) -> TeacherIndex | None:
        """Расписание преподавателей — перевёрнутый снимок, считается один раз."""
        with self._lock:
            # Под замком: иначе поток запроса, строящий индекс по прежнему
            # снимку, запишет его поверх индекса нового снимка из put.
            if self._snapshot is None:
                return None
            if self._teachers is None:
                self._teachers = build_index(self._snapshot)
            return self._teachers

    def put(
        self, snapshot: Snapshot, generated: dt.datetime, teachers: TeacherIndex | None = None
    ) -> None:
        """`teachers` — индекс, уже собранный по этому снимку: его не строят заново."""
        with self._lock:
            snapshot.published_filling = snapshot.count_filling()
            self._write(snapshot, generated)
            self._snapshot = snapshot
            self._generated = generated
            self._teachers = teachers
            self._remember_teachers(generated.astimezone(_zone()).date())

    def known_teacher(self, teacher_id: str) -> str | None:
        """Имя преподавателя, если он был хоть в одном снимке за SEEN_KEEP_DAYS."""
        cutoff = _today() - dt.timedelta(days=SEEN_KEEP_DAYS)
        entry = self._load_seen().get(teacher_id)
        return entry["name"] if self._recent(entry, cutoff) else None

    @staticmethod
    def _recent(entry: object, cutoff: dt.date) -> bool:
        if not isinstance(entry, dict) or not isinstance(entry.get("name"), str):
            return False
        try:
            return dt.date.fromisoformat(entry["seen"]) >= cutoff
        except (KeyError, TypeError, ValueError):
            return False

    def _load_seen(self) -> dict[str, dict]:
        if self._seen is None:
            try:
                data = json.loads(self.seen_path.read_text("utf-8"))
                self._seen = data if isinstance(data, dict) else {}
            except (OSError, ValueError):
                self._seen = {}
        return self._seen

    def _remember_teachers(self, today: dt.date) -> None:
        seen = dict(self._load_seen())
        for tid, name in self.teachers.names.items():
            seen[tid] = {"name": name, "seen": today.isoformat()}
        cutoff = today - dt.timedelta(days=SEEN_KEEP_DAYS)
        seen = {k: v for k, v in seen.items() if self._recent(v, cutoff)}
        self._seen = seen
        try:
            write_json(self.seen_path, seen)
        except OSError as exc:
            # Удобство, а не снимок: из-за него запись снимка не считается неудачной.
            log.warning("список знакомых преподавателей не записался: %s", exc)

    def load(self) -> bool:
        """Поднимает снимок с диска. False, если его нет или он испорчен.

        Испорчен основной — поднимается прежний, snapshot.prev.json: лучше
        снимок двадцатиминутной давности, чем 503 до конца первого разбора.
        """
        for path in (self.path, self.previous):
            try:
                data = json.loads(path.read_text("utf-8"))
                snapshot = _from_dict(data["snapshot"])
                generated = dt.datetime.fromisoformat(data["generated"])
                snapshot.published_filling = snapshot.count_filling()
            except OSError as exc:
                log.info("снимок %s не поднялся: %s", path.name, exc)
                continue
            except (KeyError, ValueError, TypeError, AttributeError) as exc:
                log.warning("снимок %s испорчен: %s", path.name, exc)
                continue
            if path is self.previous:
                log.warning("основной снимок не поднялся — беру прежний, %s", path.name)
            with self._lock:
                self._snapshot, self._generated, self._teachers = snapshot, generated, None
            return True
        return False

    def _write(self, snapshot: Snapshot, generated: dt.datetime) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        try:
            previous = json.loads(self.path.read_text("utf-8"))
            _from_dict(previous["snapshot"])
            dt.datetime.fromisoformat(previous["generated"])
        except FileNotFoundError:
            pass
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            # При восстановлении из резерва основной файл ещё может быть испорчен.
            log.warning("основной снимок не прочитан — оставляю резервный")
        else:
            try:
                write_json(self.previous, previous)
            except OSError as exc:
                log.warning("не смог сохранить предыдущий снимок: %s", exc)
        payload = {"generated": generated.isoformat(), "snapshot": _to_dict(snapshot)}
        write_json(self.path, payload)


def _to_dict(snapshot: Snapshot) -> dict:
    return {
        "sheet_title": snapshot.sheet_title,
        "groups": [
            {"name": g.name, "id": g.id, "column": g.column} for g in snapshot.groups
        ],
        "dates": [d.isoformat() for d in snapshot.dates],
        "places": {
            day.isoformat(): {"gid": place.gid, "row": place.row}
            for day, place in snapshot.places.items()
        },
        "sheet_columns": snapshot.sheet_columns,
        "day_columns": {
            gid: {day.isoformat(): col for day, col in days.items()}
            for gid, days in snapshot.day_columns.items()
        },
        "schedule": {
            gid: {
                day.isoformat(): [_lesson_to_dict(x) for x in lessons]
                for day, lessons in by_date.items()
            }
            for gid, by_date in snapshot.schedule.items()
        },
        "unread": {
            gid: {day.isoformat(): kept for day, kept in days.items()}
            for gid, days in snapshot.unread.items()
        },
        "unread_why": snapshot.unread_why,
        "unread_since": snapshot.unread_since.isoformat() if snapshot.unread_since else None,
        "bells": {day.isoformat(): grid for day, grid in snapshot.bells.items()},
    }


def _lesson_to_dict(lesson: Lesson) -> dict:
    return {
        "number": lesson.number,
        "subject": lesson.subject,
        "kind": lesson.kind,
        "teachers": list(lesson.teachers),
        "room": lesson.room,
        "url": lesson.url,
        "online": lesson.online,
        "cancelled": lesson.cancelled,
        "note": lesson.note,
    }


def _from_dict(data: dict) -> Snapshot:
    snapshot = Snapshot(
        sheet_title=data["sheet_title"],
        groups=[GroupRef(**g) for g in data["groups"]],
        dates=[dt.date.fromisoformat(d) for d in data["dates"]],
    )
    # Снимки до 14 сентября 2026 записаны без мест: тогда ссылка «открыть
    # таблицу» просто откроет книгу.
    snapshot.places = {
        dt.date.fromisoformat(day): SheetPlace(gid=place.get("gid"), row=int(place["row"]))
        for day, place in data.get("places", {}).items()
    }
    # Снимки до 23 сентября 2026 — без колонок по листам: тогда колонка из groups.
    snapshot.sheet_columns = {
        gid: {group: int(column) for group, column in columns.items()}
        for gid, columns in data.get("sheet_columns", {}).items()
    }
    snapshot.day_columns = {
        gid: {dt.date.fromisoformat(day): int(col) for day, col in days.items()}
        for gid, days in data.get("day_columns", {}).items()
    }
    snapshot.schedule = {
        gid: {
            dt.date.fromisoformat(day): [
                Lesson(
                    number=x["number"],
                    subject=x["subject"],
                    kind=x["kind"],
                    teachers=tuple(x["teachers"]),
                    room=x["room"],
                    url=x["url"],
                    online=x["online"],
                    cancelled=x["cancelled"],
                    note=x.get("note"),
                )
                for x in lessons
            ]
            for day, lessons in by_date.items()
        }
        for gid, by_date in data["schedule"].items()
    }
    snapshot.unread = {
        gid: {dt.date.fromisoformat(day): bool(kept) for day, kept in days.items()}
        for gid, days in data.get("unread", {}).items()
    }
    snapshot.unread_why = list(data.get("unread_why", []))
    if data.get("unread_since"):
        snapshot.unread_since = dt.datetime.fromisoformat(data["unread_since"])
    snapshot.bells = {
        dt.date.fromisoformat(day): {str(n): [str(t) for t in span] for n, span in grid.items()}
        for day, grid in data.get("bells", {}).items()
    }
    return snapshot
