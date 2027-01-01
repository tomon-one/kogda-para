"""Сверка расписания групп с отдельной выгрузкой преподавателей за ту же неделю.

Предмет, дата и номер пары должны совпадать у указанной группы. Это помогает
выявить сдвиг отдельных колонок, даже когда общий объём листа не изменился,
и подтвердить повторно внесённую неделю. Отсутствие пары ничего не доказывает,
поскольку для общей лекции может быть указана только одна группа.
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
from ..parser.native import parse_auxiliary, parse_teacher_sheet
from ..parser.teacher_sheet import TeacherPair, same_subject, sheet_week
from ..sources import gsheets, sheet_index
from ..storage.atomic import write_json
from . import alerts
from .clock import RefreshTimeout

log = logging.getLogger(__name__)

# Расхождение на весь день или у нескольких групп может указывать на сдвиг.
# Для одной группы с двумя парами достаточно тихого уведомления.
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
    """Определяет, достаточно ли расхождений для звукового оповещения."""
    if any(m.total >= LOUD_PAIRS for m in fresh):
        return True
    groups: dict[dt.date, set[str]] = defaultdict(set)
    for m in found:
        groups[m.day].add(m.group)
    return any(len(groups[m.day]) >= 2 for m in fresh)


def compare(snapshot: Snapshot, pairs: list[TeacherPair], today: dt.date) -> list[Mismatch]:
    # На сверку недели нужны только опубликованные даты и предметы, без всего семестра и ссылок.
    days = {p.day for p in pairs if p.day >= today}.intersection(published(snapshot, today))
    if not days:
        return []
    found = parse_auxiliary("--crosscheck", {
        "names": {g.id: g.name for g in snapshot.groups},
        "schedule": {
            gid: {d.isoformat(): [(l.number, l.subject) for l in rows[d]] for d in days if d in rows}
            for gid, rows in snapshot.schedule.items()
        },
        "pairs": [(p.day.isoformat(), p.number, p.subject, p.group) for p in pairs if p.day in days],
    })
    out = []
    for item in found:
        day = dt.date.fromisoformat(item["day"])
        unread = day in snapshot.unread.get(item["id"], {})
        out.append(Mismatch(item["group"], day, item["matched"], item["total"], unread))
    return out


def teacher_evidence(today: dt.date) -> Callable[[dt.date], list[TeacherPair]]:
    """Загружает листы из Google только при необходимости проверить спорный день."""
    @lru_cache(maxsize=1)
    def weeks():
        try:
            sheets = sheet_index.list_sheets(max_age=dt.timedelta(hours=1))
        except RefreshTimeout:
            raise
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
        except RefreshTimeout:
            raise
        except Exception as exc:
            log.warning("сверка шапки: лист %r не прочитан: %s", title, sheet_index.hide_key(exc))
            return []

    def for_day(day):
        if not today <= day <= today + AHEAD or gsheets.throttled():
            return []
        # Заголовок без года может совпасть у прошлогоднего листа.
        # Берём только те листы, где сама выгрузка содержит нужную дату.
        matching = []
        signature = None
        for sheet, (start, end) in weeks():
            if start <= day <= end:
                pairs = [pair for pair in load(sheet.gid, sheet.title) if pair.day == day]
                if pairs:
                    # Совпадающие выгрузки за одну дату учитываются один раз. При расхождении
                    # нельзя определить, какая из них верна.
                    current = {(p.group, p.number, p.subject) for p in pairs}
                    if signature is not None and current != signature:
                        return []
                    signature = current
                    matching = pairs
        return matching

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

        # Проверка требует достаточного числа разных пар и групп. Повтор одной пары
        # у нескольких преподавателей учитывается один раз.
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
    """Для сверки нужен свежий снимок. При сбое обновления `snapshot` вернёт None."""

    def __init__(self, snapshot: Callable[[], Snapshot | None], directory: pathlib.Path | None = None):
        self.snapshot = snapshot
        # Сохраняем уже отправленные предупреждения, чтобы не повторять их после перезапуска.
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
        # Если запись на диск не удалась, до перезапуска достаточно отметки в памяти.
        # Сбой записи не должен помешать отправке.
        try:
            write_json(self.path, sorted([g, d.isoformat()] for g, d in self.reported))
        except OSError as exc:
            log.warning("crosscheck.json не записался: %s", exc)

    def run(self) -> None:
        snap = self.snapshot()
        if snap is None or settings.freeze:
            return
        # При ответе 429 приоритет у загрузки основного расписания.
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
                found += compare(snap, pairs, today)
            except Exception as exc:
                log.warning("сверка: лист %r не прочитан: %s", sheet.title, sheet_index.hide_key(exc))
                failed.append(week)
                if not sheet_index._is_network(exc):
                    broken.append(sheet.title)
                continue
            checked += len(pairs)
        log.info("сверка с листами преподавателей: листов %d, пар %d, расхождений %d",
                 len(weeks), checked, len(found))
        # Непрочитанные дни уже в тревоге «не прочитаны» — второй раз о них не говорим.
        found = [m for m in found if not m.unread]
        if broken:
            # О недоступности сверки этих недель сообщаем раз в сутки без звука.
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
        # Сохраняем сведения о расхождениях при сбое загрузки, чтобы не повторять
        # оповещения после восстановления.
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
