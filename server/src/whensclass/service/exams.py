"""Отдельный график промежуточной аттестации: группа по строкам, даты по колонкам."""

import datetime as dt
import json
import logging
import re
import threading
from zoneinfo import ZoneInfo

from ..config import settings
from ..domain.ids import group_id
from ..domain.teachers import same_person, teacher_id
from ..parser.native import parse_auxiliary
from ..sources import gsheets, sheet_index
from ..storage.atomic import write_json

log = logging.getLogger(__name__)


def parse_exams(text):
    return parse_auxiliary("--exams", text)


EXAM_URL = re.compile(r'https?://[^\s<>"«»]+', re.IGNORECASE)


def prepare_links(rows, snapshot=None, teachers=None):
    """Отделяем ссылки для кнопок от подписей. Исходные ячейки остаются в parts."""
    for row in rows:
        names = {n.strip() for n in re.split(r"\s+и\s+|[,;\n]", row["group"]) if n.strip()}
        group_ids = {group_id(n) for n in names}
        if snapshot:
            group_ids.update(g.id for g in snapshot.groups if g.name.split("/")[0] in names)
        for event in row["events"]:
            text = "\n".join([event["title"], *event["details"], event["place"]])
            links = list(dict.fromkeys(url.rstrip(".,;)") for url in EXAM_URL.findall(text)))
            if links:
                people = set()
                for line in event["details"]:
                    for name in re.split(r"[,;]", line):
                        if not re.fullmatch(r"[а-яёА-ЯЁ-]+(?:[ .]+[а-яёА-ЯЁ-]+){1,2}\.?", name.strip()):
                            continue
                        tid = teacher_id(name)
                        people.add(tid)
                        if teachers and tid not in teachers.names and (full := same_person(teachers, name)):
                            people.add(full)
                event["links"] = links
                event["audience"] = sorted(["group:" + g for g in group_ids] + ["teacher:" + t for t in people])


def linked_events(rows):
    for row in rows:
        for event in row["events"]:
            for link in event.get("links", []):
                yield (row["date"], row["group"], EXAM_URL.sub("", event["title"]).strip(), link), event


class ExamsSource:
    def __init__(self, directory, store=None, on_links=None):
        self.store = store
        self.on_links = on_links
        self._lock = threading.Lock()
        self.path = directory / "exams.json"
        self.payload = None
        try:
            self.payload = json.loads(self.path.read_text())
        except FileNotFoundError:
            pass
        except (ValueError, OSError):
            log.warning("не удалось прочитать сохранённый график экзаменов")

    def refresh(self):
        if settings.freeze or gsheets.throttled() or not self._lock.acquire(blocking=False):
            return
        try:
            sheets = sheet_index.list_sheets(max_age=dt.timedelta(hours=1))
            candidates = [s for s in sheets if not s.hidden and "промежуточной аттестации" in s.title.lower()]
            rows = []
            if candidates:
                sheet = candidates[-1]
                rows = parse_exams(gsheets.fetch_sheet_csv(sheet.gid, sheet.title))
                if rows[-1]["date"] < dt.datetime.now(ZoneInfo(settings.timezone)).date().isoformat():
                    rows = []
            if self.store and rows:
                snapshot, _, teachers = self.store.read_view(include_teachers=True)
                prepare_links(rows, snapshot, teachers)
            else:
                prepare_links(rows)
            payload = {"v": 1, "rows": rows}
            if payload != self.payload:
                previous = self.payload
                notify = previous is not None and self.on_links
                if notify:
                    # Прежняя версия хранила ссылки в тексте. Первый запуск после обновления
                    # не должен объявить уже опубликованные ссылки новыми.
                    old_rows = parse_auxiliary("--exams", previous["rows"])
                    prepare_links(old_rows)
                    old = dict(linked_events(old_rows))
                write_json(self.path, payload)
                self.payload = payload
                if notify:
                    self.on_links([(key, event) for key, event in linked_events(rows) if key not in old])
        except Exception as exc:
            log.warning("график экзаменов не обновился: %s", sheet_index.hide_key(exc))
        finally:
            self._lock.release()
