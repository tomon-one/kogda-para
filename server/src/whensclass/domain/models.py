"""Модели расписания не зависят от структуры таблицы и версии JSON API."""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from datetime import date, datetime


def a1_column(column: int) -> str:
    """Переводит номер колонки с нуля в формат Google Sheets для ссылок и сообщений об ошибках.

    Примеры 0 → A, 26 → AA, 664 → YO.
    """
    letters = ""
    n = column + 1
    while n:
        n, rem = divmod(n - 1, 26)
        letters = chr(65 + rem) + letters
    return letters


class SheetNotFound(LookupError):
    """Поиск или сверка не нашли лист на нужный день."""


class SourceFormatChanged(Exception):
    """Нераспознанный формат таблицы. Служба сохраняет прежний снимок и сообщает об ошибке."""


class ChangedAgainstPrevious(SourceFormatChanged):
    """Расхождение с принятым снимком при сдвиге, пропаже групп или безымянном заголовке.

    Пока предыдущий снимок остаётся эталоном, повторная проверка также отклонит
    изменение. После ручной проверки его можно подтвердить через `accept-next`.
    """


class SheetTooSmall(SourceFormatChanged):
    """В листе расписания недостаточно дат или пар.

    Незаполненный следующий лист можно пропустить. Если единственный лист
    начинается после сегодняшнего дня (`starts`), то пропускается и он.
    """

    def __init__(self, message: str, starts: date | None = None):
        super().__init__(message)
        self.starts = starts


@dataclass(frozen=True)
class GroupRef:
    """Группа и колонка таблицы, в которой лежат её пары."""

    name: str
    id: str
    column: int


@dataclass(frozen=True)
class SheetPlace:
    """Лист и строка дня для ссылки на нужную ячейку, например `#gid=...&range=ZK130`."""

    gid: str | None
    row: int   # как в интерфейсе Sheets: с единицы


@dataclass(frozen=True)
class Lesson:
    number: int
    subject: str
    kind: str | None = None          # Лек, Пр, ... — как в таблице
    teachers: tuple[str, ...] = ()   # у пары может быть несколько преподавателей
    room: str | None = None
    url: str | None = None           # вебинар вместо аудитории
    # Занятие идёт не в аудитории. Ссылка есть не всегда: чаще в колонке
    # аудитории просто написано «онлайн», а ссылку дают позже или в чате.
    online: bool = False
    cancelled: bool = False
    note: str | None = None          # приписка из таблицы: «преподаватель заболел»


@dataclass
class Snapshot:
    """Разобранный лист целиком."""

    sheet_title: str
    groups: list[GroupRef] = field(default_factory=list)
    # id группы -> дата -> пары, отсортированные по номеру
    schedule: dict[str, dict[date, list[Lesson]]] = field(default_factory=dict)
    dates: list[date] = field(default_factory=list)
    # дата -> где она в книге. Пусто у снимков, записанных до появления поля.
    places: dict[date, SheetPlace] = field(default_factory=dict)
    # gid листа → id группы → колонка. В `groups` хранится раскладка первого листа.
    sheet_columns: dict[str, dict[str, int]] = field(default_factory=dict)
    # id группы → дата → колонка под повторным заголовком. При смене раскладки
    # по основной колонке ссылка открыла бы чужую группу.
    day_columns: dict[str, dict[date, int]] = field(default_factory=dict)
    # Блоки главного заголовка без имени: колонка -> сколько под ней пар.
    # Только для проверки при обновлении, на диск не пишется.
    unnamed: dict[int, int] = field(default_factory=dict)
    # Дата → строка, из которой прочитан день. При дублировании недели это может быть
    # второе вхождение даты. На диске положение ячейки хранится в `places`.
    day_rows: dict[date, int] = field(default_factory=dict, compare=False)
    # id группы → непрочитанная дата → наличие даты в прежнем снимке.
    # При True в schedule сохранены прежние пары, если они были.
    unread: dict[str, dict[date, bool]] = field(default_factory=dict)
    # Причины и время начала ошибок чтения для уведомления владельца.
    unread_why: list[str] = field(default_factory=list)
    unread_since: datetime | None = None
    # Звонки дня, как они стоят в листе: дата -> номер пары -> начало и конец.
    # Дня нет — время в листе не прочиталось или снимок записан до появления поля.
    bells: dict[date, dict[str, list[str]]] = field(default_factory=dict)
    # Заполняется после склейки листов и восстановления непрочитанных дней.
    published_filling: tuple[Counter[date], int] | None = field(
        default=None, init=False, repr=False, compare=False,
    )

    def count_filling(self) -> tuple[Counter[date], int]:
        busy: Counter[date] = Counter()
        for by_date in self.schedule.values():
            for day, lessons in by_date.items():
                if lessons:
                    busy[day] += 1
        return busy, max((busy[day] for day in self.dates), default=0)

    def unread_from(self, today: date) -> set[tuple[str, date]]:
        return {(gid, day) for gid, days in self.unread.items() for day in days if day >= today}

    def unread_summary(self, affected: set[tuple[str, date]]) -> str:
        groups_by_day: dict[date, set[str]] = {}
        names = {group.id: group.name for group in self.groups}
        for gid, day in affected:
            groups_by_day.setdefault(day, set()).add(names.get(gid, gid))
        parts = []
        for day, groups in sorted(groups_by_day.items())[:3]:
            examples = ", ".join(sorted(groups)[:5])
            rest = f" и ещё {len(groups) - 5}" if len(groups) > 5 else ""
            parts.append(f"{day:%d.%m}: {examples}{rest}")
        if len(groups_by_day) > 3:
            parts.append(f"ещё дат: {len(groups_by_day) - 3}")
        return "; ".join(parts)

    def column_of(
        self, group: GroupRef, day: date | None = None, gid: str | None = None
    ) -> int:
        """Колонка группы для указанного дня или листа.

        Приоритет у колонки дня, так как раскладка может меняться даже внутри листа.
        """
        if gid is None and day is not None and (moved := self.day_columns.get(group.id, {}).get(day)) is not None:
            return moved
        if gid is None and day is not None and day in self.places:
            gid = self.places[day].gid
        return self.sheet_columns.get(gid or "", {}).get(group.id, group.column)

    @property
    def coverage(self) -> tuple[date, date] | None:
        return (self.dates[0], self.dates[-1]) if self.dates else None

    def for_sheet(self, title: str, gid: str) -> Snapshot | None:
        """Опубликованные дни одного листа со ссылками, звонками и пометками."""
        dates = [day for day in self.dates if day in self.places and self.places[day].gid == gid]
        if not dates:
            return None
        days = set(dates)

        def select(by_day: dict) -> dict:
            return {day: value for day, value in by_day.items() if day in days}

        schedule = {key: part for key, by in self.schedule.items() if (part := select(by))}
        unread = {key: part for key, by in self.unread.items() if (part := select(by))}
        columns = self.sheet_columns.get(gid, {})
        return Snapshot(
            sheet_title=title, dates=dates, places=select(self.places), bells=select(self.bells),
            groups=[g for g in self.groups if g.id in columns or g.id in schedule or g.id in unread],
            sheet_columns={gid: columns}, schedule=schedule, unread=unread,
            day_columns={key: part for key, by in self.day_columns.items() if (part := select(by))},
            unread_why=self.unread_why if unread else [],
        )

    def merged_with(self, other: Snapshot) -> Snapshot:
        """Объединяет расписания соседних листов.

        При пересечении дат приоритет у первого листа. Если на нём осталась только дата,
        а на втором есть занятия, день берётся целиком со второго листа. Так пары, звонки,
        ссылки и пометки о непрочитанных днях остаются согласованными.
        """
        combined = Snapshot(
            sheet_title=f"{self.sheet_title} + {other.sheet_title}",
            groups=list(self.groups),
        )
        known = {g.id for g in self.groups}
        combined.groups += [g for g in other.groups if g.id not in known]

        def busy(snapshot: Snapshot) -> set[date]:
            return {day for by in snapshot.schedule.values() for day, ls in by.items() if ls}

        mine, theirs = busy(self), busy(other)
        own = set(self.dates)
        # Дни второго листа: которых нет в первом или где в первом пустой каркас.
        second = {day for day in set(other.dates) | theirs
                  if day not in own or (day not in mine and day in theirs)}

        def pick(first: dict, from_other: dict, fill: bool = True) -> dict:
            # В режиме fill второй лист восполняет пропуски первого, например время звонков.
            # Пометки о непрочитанных днях берутся только с листа, откуда взят день.
            base = from_other if fill else {day: v for day, v in from_other.items() if day in second}
            return {**base, **{day: v for day, v in first.items() if day not in second}}

        for gid in {g.id for g in combined.groups}:
            combined.schedule[gid] = pick(self.schedule.get(gid, {}), other.schedule.get(gid, {}))

        for gid in set(self.unread) | set(other.unread):
            days = pick(self.unread.get(gid, {}), other.unread.get(gid, {}), fill=False)
            if days:
                combined.unread[gid] = days
        combined.unread_why = list(dict.fromkeys(self.unread_why + other.unread_why))
        combined.dates = sorted(own | set(other.dates))
        combined.places = pick(self.places, other.places)
        combined.bells = pick(self.bells, other.bells)
        combined.sheet_columns = {**other.sheet_columns, **self.sheet_columns}
        for gid in set(self.day_columns) | set(other.day_columns):
            if cols := pick(self.day_columns.get(gid, {}), other.day_columns.get(gid, {}), fill=False):
                combined.day_columns[gid] = cols
        return combined

    def total_lessons(self) -> int:
        return sum(
            len(lessons)
            for by_date in self.schedule.values()
            for lessons in by_date.values()
        )
