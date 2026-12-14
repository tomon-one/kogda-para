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
from ..parser.export import read_csv
from ..sources import gsheets, sheet_index
from ..storage.atomic import write_json

log = logging.getLogger(__name__)
DATE = re.compile(r"^(\d{2}\.\d{2}\.\d{4})(?:\s|$)")
GROUP = re.compile(r"[А-ЯЁA-Z]+[-–]\d+", re.I)


TIME = re.compile(r"^([01]?\d|2[0-3])[:-]([0-5]\d)(?=[,\s]|$)[,\s]*")


def exam_events(parts):
    events = []
    for part in parts:
        lines = [line.strip() for line in part["text"].splitlines() if line.strip()]
        place = part["place"].strip()
        match = TIME.match(place)
        time = ""
        if match:
            time = f"{int(match[1]):02}:{match[2]}"
            place = place[match.end():].strip()
        # Вторая строка той же записи может содержать преподавателя и даже время.
        if not events or (time and events[-1]["time"]):
            events.append({"title": lines.pop(0) if lines else "", "details": [], "time": "", "place": ""})
        event = events[-1]
        event["details"].extend(lines)
        if time:
            event["time"] = time
        if place:
            event["place"] = "\n".join(filter(None, (event["place"], place)))
    return events


def parse_exams(text):
    rows = read_csv(text)
    for index, row in enumerate(rows):
        group_col = next((i for i, cell in enumerate(row) if "группа" in cell.lower()), None)
        if group_col is not None and any(DATE.match(c.strip()) for c in row):
            break
    else:
        raise ValueError("нет шапки с группой и датами")
    dates = {}
    labels = rows[index + 1] if index + 1 < len(rows) else []
    for col, cell in enumerate(row[group_col + 1:], group_col + 1):
        if not cell.strip():
            continue
        match = DATE.match(cell.strip())
        if not match or col + 1 >= len(labels) or "аудитор" not in labels[col + 1].lower():
            raise ValueError("неизвестная раскладка колонок даты")
        dates[col] = dt.datetime.strptime(match[1], "%d.%m.%Y").date().isoformat()
    if len(set(dates.values())) != len(dates):
        raise ValueError("повтор даты в шапке")
    group = ""
    blocks = {}
    for row in rows[index + 2:]:
        if not any(c.strip() for c in row):
            continue
        name = row[group_col].strip() if group_col < len(row) else ""
        if name:
            if not GROUP.search(name):
                raise ValueError("неизвестное название группы")
            group = name
        for col, day in dates.items():
            cells = [c.strip() for c in row[col:col + 2]]
            if not any(cells):
                continue
            if not group:
                raise ValueError("запись без группы")
            parts = blocks.setdefault((day, group), [])
            parts.append({"text": cells[0], "place": cells[1] if len(cells) > 1 else ""})
    if not blocks:
        raise ValueError("нет записей")
    return [{"date": d, "group": g, "parts": parts, "events": exam_events(parts)}
            for (d, g), parts in sorted(blocks.items())]


EXAM_URL = re.compile(r'https?://[^\s<>"«»]+', re.I)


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
                        if teachers and tid not in teachers.names:
                            if full := same_person(teachers, name):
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
            prepare_links(rows, self.store.snapshot if self.store else None, self.store.teachers if self.store else None)
            payload = {"v": 1, "rows": rows}
            if payload != self.payload:
                previous = self.payload
                write_json(self.path, payload)
                self.payload = payload
                if previous is not None and self.on_links:
                    # Прежняя версия хранила ссылки в тексте. Первый запуск после обновления
                    # не должен объявить уже опубликованные ссылки новыми.
                    old_rows = [{"date": r["date"], "group": r["group"], "events": exam_events(r["parts"])}
                                for r in previous["rows"]]
                    prepare_links(old_rows)
                    old = dict(linked_events(old_rows))
                    self.on_links([(key, event) for key, event in linked_events(rows) if key not in old])
        except Exception as exc:
            log.warning("график экзаменов не обновился: %s", sheet_index.hide_key(exc))
        finally:
            self._lock.release()
