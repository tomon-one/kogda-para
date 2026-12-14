"""Сверка разбора с листами преподавателей колледжа.

Лист преподавателей — отдельная выгрузка той же недели. Пара в нём есть — у
названной группы в тот же день под тем же номером у нас должен быть тот же
предмет. Не сходится большинство пар группы за день — значит, мы читаем её
колонку не там: сдвиг блока, неделя не тем способом, стёртая колонка. Так
ловится то, что шлюзы по объёму пропускают, пока ошибка у одной-двух групп.

Положительные совпадения также помогают отличить перепечатанную неделю.
Отсутствие пары в листе преподавателей само по себе ничего не подтверждает:
поток записан одной группой.
"""

from __future__ import annotations

import datetime as dt
import json
import logging
import pathlib
import re
import zoneinfo
from collections import defaultdict
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from functools import lru_cache

from ..api.published import published
from ..config import settings
from ..domain.ids import group_id
from ..domain.models import Snapshot
from ..parser.dates import date_rows
from ..parser.export import read_csv
from ..parser.groups import split_group_names
from ..parser.native import parse_teacher_sheet
from ..parser.teacher_sheet import TeacherPair, same_subject, sheet_week
from ..sources import gsheets, sheet_index
from ..storage.atomic import write_json
from . import alerts

log = logging.getLogger(__name__)

# Группа-день расходится, если пар для сверки хватает и сошлось меньше половины:
# одна несошедшаяся пара — поздняя правка листа групп («Кураторский час»
# вместо пары), а не сдвиг.
MIN_PAIRS = 2
MIN_SHARE = 0.5
# Сдвиг колонки задевает весь день группы или соседние группы разом; одна
# группа с двумя парами — обычно колледж поправил один лист без другого.
# Такое приходит без звука.
LOUD_PAIRS = 3
# Насколько вперёд смотреть листы: дальше колледж их ещё не выкладывает.
AHEAD = dt.timedelta(days=14)


@dataclass(frozen=True)
class Mismatch:
    group: str
    day: dt.date
    matched: int
    total: int
    unread: bool


def loud(found: list[Mismatch], fresh: list[Mismatch]) -> bool:
    """Будить ли владельца: похоже ли новое расхождение на сдвиг колонки."""
    if any(m.total >= LOUD_PAIRS for m in fresh):
        return True
    groups: dict[dt.date, set[str]] = defaultdict(set)
    for m in found:
        groups[m.day].add(m.group)
    return any(len(groups[m.day]) >= 2 for m in fresh)


def compare(snapshot: Snapshot, pairs: list[TeacherPair], today: dt.date) -> list[Mismatch]:
    names = {g.id: g.name for g in snapshot.groups}
    by_group_day: dict[tuple[str, dt.date], list[TeacherPair]] = defaultdict(list)
    for p in pairs:
        if p.day < today:
            continue
        for name in split_group_names(p.group):
            try:
                gid = group_id(name)
            except ValueError:
                continue
            # Имя, которого нет в листе групп (прежнее имя в выгрузке), — не сверяем.
            if gid in names:
                by_group_day[(gid, p.day)].append(p)
    out = []
    # Только выложенные дни: дня нет в листе групп или там пустой каркас дат
    # (следующий лист не дописан или не принят, недописанный хвост) — сверять
    # не с чем, пустота тут не наша ошибка чтения.
    days = set(published(snapshot, today))
    for (gid, day), theirs in sorted(by_group_day.items(), key=lambda kv: (kv[0][1], names[kv[0][0]])):
        if day not in days:
            continue
        ours = snapshot.schedule.get(gid, {}).get(day, [])
        # У пары двух преподавателей в их листе две записи — это одна пара группы.
        theirs = list({(p.number, p.subject): p for p in theirs}.values())
        matched = sum(
            1 for p in theirs
            if any(x.number == p.number and same_subject(p.subject, x.subject) for x in ours)
        )
        if len(theirs) >= MIN_PAIRS and matched < MIN_SHARE * len(theirs):
            out.append(Mismatch(names[gid], day, matched, len(theirs), day in snapshot.unread.get(gid, {})))
    return out


def teacher_evidence(today: dt.date) -> Callable[[dt.date], list[TeacherPair]]:
    """Листы для спорного дня: не ходить в Google до запроса доказательств."""
    @lru_cache(maxsize=1)
    def weeks():
        try:
            sheets = sheet_index.list_sheets(max_age=dt.timedelta(hours=1))
        except Exception as exc:
            log.warning("сверка шапки: список листов не получен: %s", sheet_index.hide_key(exc))
            return []
        return [
            (sheet, week) for sheet in sheets
            if not sheet.hidden and sheet.gid and (week := sheet_week(sheet.title, today))
        ]

    @lru_cache(maxsize=4)
    def load(gid, title):
        if gsheets.throttled():
            return []
        try:
            return parse_teacher_sheet(gsheets.fetch_sheet_csv(gid, title))
        except Exception as exc:
            log.warning("сверка шапки: лист %r не прочитан: %s", title, sheet_index.hide_key(exc))
            return []

    def for_day(day):
        if not today <= day <= today + AHEAD or gsheets.throttled():
            return []
        # Заголовок без года может совпасть у прошлогоднего листа.
        # Берём только те листы, где сама выгрузка содержит нужную дату.
        matching = []
        for sheet, (start, end) in weeks():
            if start <= day <= end:
                pairs = [pair for pair in load(sheet.gid, sheet.title) if pair.day == day]
                if pairs:
                    matching.append(pairs)
        return matching[0] if len(matching) == 1 else []

    return for_day


def retyped_day_evidence(
    previous: Snapshot, current: Snapshot, sources: Mapping[str, str],
    teacher_pairs: Callable[[dt.date], list[TeacherPair]],
) -> Callable[[dt.date, list[str]], bool]:
    """Подтверждение замены дня нижней копией того же листа."""
    known = {g.id for g in previous.groups} & {g.id for g in current.groups}

    @lru_cache(maxsize=2)
    def first_rows(gid):
        return date_rows([row[0] if row else "" for row in read_csv(sources[gid])])

    def confirms(day: dt.date, emptied: list[str]) -> bool:
        old, new = previous.places.get(day), current.places.get(day)
        if (not known.issuperset(emptied)
                or old is None or new is None or old.gid != new.gid or old.gid not in sources
                or not old.row or not new.row or old.row >= new.row
                or first_rows(old.gid).get(day) != old.row):
            return False

        evidence = set()
        for pair in teacher_pairs(day):
            for name in split_group_names(pair.group):
                try:
                    gid = group_id(name)
                except ValueError:
                    continue
                if gid in known:
                    evidence.add((gid, pair.number, pair.subject))

        # Повторные записи пары у нескольких преподавателей не увеличивают
        # объём доказательств. Для разрешения нужна существенная часть дня.
        groups = {gid for gid, _, _ in evidence}
        if len(evidence) < 40 or len(groups) < 20 or groups.intersection(emptied):
            return False

        def matches(snapshot):
            return sum(
                any(lesson.number == number and not lesson.cancelled and same_subject(subject, lesson.subject)
                    for lesson in snapshot.schedule.get(gid, {}).get(day, ()))
                for gid, number, subject in evidence if day not in snapshot.unread.get(gid, {})
            )

        before, after = matches(previous), matches(current)
        if after * 100 < 95 * len(evidence) or (after - before) * 5 < len(evidence):
            return False
        log.info("новая копия %s подтверждена листом преподавателей: %d против %d из %d",
                 day, after, before, len(evidence))
        return True

    return confirms


class CrossCheck:
    """`snapshot` — принятый снимок или None, когда сверять нельзя (служба держит
    прежний лист: новый лист преподавателей разошёлся бы с ним целиком)."""

    def __init__(self, snapshot: Callable[[], Snapshot | None], directory: pathlib.Path | None = None):
        self.snapshot = snapshot
        # О чём уже сказано — на диске: служба перезапускается при каждой выкладке.
        self.path = directory / "crosscheck.json" if directory else None
        self.reported: set[tuple[str, dt.date]] = set()
        if self.path:
            try:
                self.reported = {
                    (g, dt.date.fromisoformat(d)) for g, d in json.loads(self.path.read_text(encoding="utf-8"))
                }
            except FileNotFoundError:
                pass
            except (OSError, ValueError, TypeError) as exc:
                log.warning("crosscheck.json не читается (%s) — начну с пустого", exc)

    def _save(self) -> None:
        if not self.path:
            return
        # Не записалось (диск) — тревога всё равно уходит: о сказанном помнит
        # память, а после перезапуска о том же скажут ещё раз — лучше, чем никогда.
        try:
            write_json(self.path, sorted([g, d.isoformat()] for g, d in self.reported))
        except OSError as exc:
            log.warning("crosscheck.json не записался: %s", exc)

    def run(self) -> None:
        snap = self.snapshot()
        if snap is None or settings.freeze:
            return
        # Листы преподавателей большие: при 429 они отняли бы у расписания последнее.
        if gsheets.throttled():
            log.info("сверка: Google недавно ответил 429 — пропускаю заход")
            return
        now = dt.datetime.now(zoneinfo.ZoneInfo(settings.timezone))
        today = now.date()
        try:
            sheets = sheet_index.list_sheets(max_age=dt.timedelta(hours=1))
        except Exception as exc:  # тревогу о сбое API шлёт list_sheets
            log.warning("сверка: список листов не получен (%s)", sheet_index.hide_key(exc))
            return
        weeks = []
        unnamed = []
        for sheet in sheets:
            if sheet.hidden or not sheet.gid or not re.search(r"препод", sheet.title, re.IGNORECASE):
                continue
            week = sheet_week(sheet.title, today)
            if week is None:
                unnamed.append(sheet.title)
            elif week[1] >= today and week[0] <= today + AHEAD:
                weeks.append((sheet, week))
        found: list[Mismatch] = []
        checked = 0
        failed: list[tuple[dt.date, dt.date]] = []
        broken = list(unnamed)
        for sheet, week in weeks:
            try:
                pairs = parse_teacher_sheet(gsheets.fetch_sheet_csv(sheet.gid, sheet.title))
            except Exception as exc:
                log.warning("сверка: лист %r не прочитан: %s", sheet.title, sheet_index.hide_key(exc))
                failed.append(week)
                if not sheet_index._is_network(exc):
                    broken.append(sheet.title)
                continue
            checked += len(pairs)
            found += compare(snap, pairs, today)
        log.info("сверка с листами преподавателей: листов %d, пар %d, расхождений %d",
                 len(weeks), checked, len(found))
        # Непрочитанные дни уже в тревоге «не прочитаны» — второй раз о них не говорим.
        found = [m for m in found if not m.unread]
        if broken:
            # Сверка не сторожит эти недели — тихо, раз в сутки.
            alerts.notify(
                "crosscheck-sheet",
                "Сверка с листами преподавателей не читает: " + "; ".join(f"«{t}»" for t in broken[:3])
                + ". Имя или раскладка листа не те (руководство по серверу, «Когда что-то не так»).",
                window=24 * 60 * 60, quiet=True,
            )
        else:
            alerts.forget("crosscheck-sheet")
        now_set = {(m.group, m.day) for m in found}
        fresh = now_set - self.reported
        # Расхождения недель, чей лист в этот заход не прочитался, держатся: иначе
        # о них сказали бы снова при следующем удачном чтении.
        kept = {(g, d) for g, d in self.reported if any(a <= d <= b for a, b in failed)}
        if now_set | kept != self.reported:
            self.reported = now_set | kept
            self._save()
        if not fresh:
            return
        shown = [m for m in found if (m.group, m.day) in fresh]
        text = "; ".join(
            f"{m.group} {m.day:%d.%m} — сошлось {m.matched} из {m.total}" for m in shown[:5]
        )
        more = f" и ещё {len(shown) - 5}" if len(shown) > 5 else ""
        alerts.notify(
            "crosscheck",
            f"Лист групп расходится с листом преподавателей: {text}{more}. Колонку читаем не "
            "там или колледж правил один лист без другого. Присмотреться (руководство по "
            "серверу, «Когда что-то не так»).",
            force=True,
            quiet=not loud(found, shown),
        )
