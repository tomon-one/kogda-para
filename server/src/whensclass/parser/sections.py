"""Объединение подгрупп из нескольких снимков расписания."""

from datetime import date

from ..domain.ids import group_id
from ..domain.models import GroupRef, Snapshot
from .groups import SUBGROUP_RE


def fill_subgroup(snapshot: Snapshot, ref: GroupRef, own: set[date]) -> None:
    """Подгруппа — часть группы: в дни, где лист пишет группу целиком (вне
    недели разделения или день не решён), у неё пары и пометки группы."""
    base = group_id(SUBGROUP_RE.fullmatch(ref.name).group(1))
    parent = next((g for g in snapshot.groups if g.id == base), None)
    for day, lessons in snapshot.schedule.get(base, {}).items():
        if day not in own:
            snapshot.schedule.setdefault(ref.id, {})[day] = list(lessons)
            snapshot.day_columns.setdefault(ref.id, {})[day] = snapshot.day_columns.get(base, {}).get(
                day, parent.column if parent else ref.column)
    for day, known_before in snapshot.unread.get(base, {}).items():
        if day not in own:
            snapshot.unread.setdefault(ref.id, {})[day] = known_before
