"""Поиск заголовков и колонок групп.

Блок группы занимает четыре колонки. В первой указаны предмет и под ним
преподаватель, две следующие пусты, в последней — аудитория, ссылка или отмена.
Заголовок может повторяться внутри листа в несколько строк.
"""

from __future__ import annotations

import itertools
import logging
import re
from collections.abc import Callable

from ..domain.ids import group_id
from ..domain.models import GroupRef, SourceFormatChanged, a1_column

log = logging.getLogger(__name__)

_HEADER_PREFIX = "Дисциплина Преподаватель "
# Латинские буквы, неотличимые от кириллицы на глаз: «Дисциплинa» с «a».
_LOOKALIKE = str.maketrans("aceopxykABCEHKMOPTXY", "асеорхукАВСЕНКМОРТХУ")
_ROOM_MARK = "Ауд."
_BLOCK_WIDTH = 4
_SPLIT_RE = re.compile(r"\s+и\s+")

MIN_GROUPS = 100


MAX_GROUPS_PER_COLUMN = 4


def split_group_names(tail: str) -> list[str]:
    """Разделяет общую колонку на группы, например «ДП-923 и ДП-1124».

    Заполнитель вроде «—» не даёт id. Колонка без допустимых имён остаётся безымянной.
    """
    parts = [p.strip() for p in _SPLIT_RE.split(tail.strip())]
    names = [p for p in parts if p and _has_id(p)]
    # Одна колонка обычно общая для двух групп. Ограничение в четыре имени
    # защищает от многократного копирования пар при ошибочном списке.
    if len(names) > MAX_GROUPS_PER_COLUMN:
        _warn_once(
            ("список", tail[:60]),
            "в заголовке колонки %d имён групп — считаю колонку безымянной", len(names),
        )
        return []
    return names


def _has_id(name: str) -> bool:
    try:
        group_id(name)
    except ValueError:
        # Для одинаковой проблемы достаточно одного предупреждения за запуск.
        _warn_once(
            ("без id", name), "вместо имени группы %r — считаю колонку безымянной", name
        )
        return False
    return True


def _distance(a: str, b: str) -> int:
    """Расстояние правки — для коротких слов, построчно."""
    row = list(range(len(b) + 1))
    for i, x in enumerate(a, 1):
        prev, row[0] = row[0], i
        for j, y in enumerate(b, 1):
            prev, row[j] = row[j], min(row[j] + 1, row[j - 1] + 1, prev + (x != y))
    return row[-1]


def _near(word: str, target: str) -> bool:
    """Допускает две правки без учёта регистра и замены букв на их латинские аналоги."""
    if abs(len(word) - len(target)) > 2:
        return False
    word = word.translate(_LOOKALIKE).casefold()
    return word == target or _distance(word, target) <= 2


def _block_head(text: str) -> tuple[bool, str | None]:
    """Распознаёт заголовок блока и извлекает часть строки с именами групп.

    Опечатка в словах «Дисциплина Преподаватель» не должна скрывать группу из выдачи.
    """
    parts = text.split(None, 2)
    if not parts or not _near(parts[0], "дисциплина"):
        return False, None
    if len(parts) < 3 or not _near(parts[1], "преподаватель"):
        return True, None
    if parts[0] != "Дисциплина" or not parts[1].startswith("Преподавател"):
        _warn_once(("шапка", parts[0], parts[1]),
                   "в главном заголовке «%s %s» — считаю шапкой блока", parts[0], parts[1])
    return True, parts[2]


def _row_columns(row: list[str]) -> dict[int, list[str]]:
    """Колонка -> имена групп, объявленные в этой строке."""
    found: dict[int, list[str]] = {}
    for col, cell in enumerate(row):
        _, tail = _block_head((cell or "").replace("\xa0", " ").strip())
        if tail:
            names = split_group_names(tail)
            if names:
                found[col] = names
    return found


def header_blocks(rows: list[list[str]], min_groups: int = MIN_GROUPS) -> set[int]:
    """Начальные колонки всех блоков в главном заголовке.

    Наличие пар под безымянным блоком (`Snapshot.unnamed`) позволяет отличить
    потерю имени от пустой заготовки для будущей группы.
    """
    for row in rows:
        if len(_row_columns(row)) >= min_groups:
            cells = [(cell or "").replace("\xa0", " ").strip() for cell in row]
            heads = {col for col, cell in enumerate(cells) if _block_head(cell)[0]}
            # При повреждённом заголовке начало блока можно восстановить по колонке аудитории.
            # Учитываются только позиции с правильным шагом между блоками.
            if heads:
                for col in range(min(heads) % _BLOCK_WIDTH, len(cells) - 3, _BLOCK_WIDTH):
                    if cells[col + 3].casefold().startswith("ауд") and \
                            all(abs(col - head) >= _BLOCK_WIDTH for head in heads):
                        heads.add(col)
            return heads
    return set()


def build_column_map(rows: list[list[str]], min_groups: int = MIN_GROUPS) -> list[GroupRef]:
    """Строит список групп по главному заголовку.

    Нарушение шага в четыре колонки или пропажа колонки аудитории вызывает
    SourceFormatChanged, поскольку принадлежность пар уже нельзя установить.
    """
    for row in rows:
        columns = _row_columns(row)
        if len(columns) >= min_groups:
            break
    else:
        raise SourceFormatChanged(
            f"не нашёл строку заголовка минимум с {min_groups} группами"
        )

    starts = sorted(columns)
    steps = {b - a for a, b in itertools.pairwise(starts)}
    if any(step % _BLOCK_WIDTH for step in steps):
        # Шаг 3 или 5 указывает на вставку или удаление колонки.
        raise SourceFormatChanged(
            f"блоки групп идут с шагом {sorted(steps)}, ожидался {_BLOCK_WIDTH}"
        )
    if steps != {_BLOCK_WIDTH}:
        # Шаг 8 — блок без имени группы: пропуск, не сдвиг. Колонка
        # аудитории соседа остаётся на своём месте.
        _warn_once(
            ("шаги", tuple(sorted(steps))), "между блоками групп есть пропуски: шаги %s",
            sorted(steps),
        )

    for col in starts:
        mark = (row[col + 3] if col + 3 < len(row) else "").strip()
        if not mark.startswith(_ROOM_MARK):
            if mark.casefold().startswith("ауд"):
                # «Ауд», «ауд.», «АУД.» — то же слово, набранное иначе.
                _warn_once(("ауд", col, mark), "в колонке %s «%s» вместо «%s»",
                           a1_column(col + 3), mark, _ROOM_MARK)
                continue
            raise SourceFormatChanged(
                f"в колонке {a1_column(col + 3)} ожидалась «{_ROOM_MARK}», а там {mark!r}"
            )

    # Если одно имя встретилось в двух колонках, обе временно остаются безымянными.
    # Уточнить имена можно по повторному заголовку. Пропажу группы с парами
    # дополнительно проверяет служба.
    where: dict[str, list[int]] = {}
    for col in starts:
        for name in columns[col]:
            where.setdefault(group_id(name), []).append(col)
    groups: list[GroupRef] = []
    for col in starts:
        for name in columns[col]:
            gid = group_id(name)
            if len(where[gid]) > 1:
                _warn_once(
                    ("дважды", gid, tuple(where[gid])),
                    "группа %r объявлена в главном заголовке дважды — в колонках %s; "
                    "обе считаю безымянными", name, where[gid],
                )
                continue
            groups.append(GroupRef(name=name, id=gid, column=col))
    return groups


# Слова многострочного заголовка и его максимальная высота в строках.
HEAD_WORDS = frozenset({"Дисциплина", "Преподаватель"})
_HEAD_ROWS = 4


def _word(row: list[str], col: int) -> str:
    return ((row[col] if col < len(row) else "") or "").strip()


def find_header_rows(
    rows: list[list[str]],
    groups: list[GroupRef],
    min_groups: int = MIN_GROUPS,
    where: Callable[[int], str] = lambda i: f"строке {i}",
    adopt: dict[int, list[str]] | None = None,
    distrust: dict[int, tuple[set[int], str]] | None = None,
    names_at: dict[int, int] | None = None,
) -> set[int]:
    """Возвращает индексы строк заголовков, которые нужно пропустить при разборе пар.

    Для однострочных заголовков набор колонок должен совпадать. У многострочных
    `distrust` хранит по каждому заголовку спорные колонки и причину расхождения.
    Пустой набор восстанавливает исходную раскладку. Без `distrust` при расхождении
    лист отклоняется.

    `adopt` сопоставляет безымянным колонкам имена из повторных заголовков,
    а `names_at` указывает строку с именами в каждом таком заголовке.
    """
    # Раскладка главного заголовка включает и колонки с повторяющимися именами,
    # которые `build_column_map` исключает из групп.
    expected: set[int] | None = None
    skip: set[int] = set()

    for i, row in enumerate(rows):
        columns = _row_columns(row)
        if columns:
            skip.add(i)
            if len(columns) >= min_groups:
                if expected is None:
                    expected = set(columns)
                elif set(columns) != expected:
                    raise SourceFormatChanged(
                        f"повторный заголовок в {where(i)} задаёт другие колонки"
                    )
            continue

        if i in skip:
            continue
        cells = {c for c, v in enumerate(row) if (v or "").strip() in HEAD_WORDS}
        if len(cells) < min_groups:
            # Единичная ячейка со словом «Дисциплина» может быть заготовкой шаблона.
            # Пропуск всех строк заголовка скрыл бы занятия других групп.
            continue
        # Строка «Дисциплина» бывает пропущена или продублирована, поэтому имена
        # ищутся в первой строке без слов заголовка.
        names = next(
            (k for k in range(i + 1, min(i + 1 + _HEAD_ROWS, len(rows)))
             if not any(_word(rows[k], c) in HEAD_WORDS for c in cells)),
            None,
        )
        if names is None or not any(
            _word(rows[k], c) == "Преподаватель" for k in range(i, names) for c in cells
        ):
            continue
        moved = _check_columnar(
            where(i), cells, rows[names], groups, adopt, reject=distrust is None,
        )
        if distrust is not None:
            distrust[i] = moved
        if names_at is not None:
            names_at[i] = names
        skip.update(range(i, names + 1))

    return skip


# Буква в скобках у прежнего вида имени группы: «СИС(а)-926/1».
_PREVIOUS_FORM = re.compile(r"\([^)]*\)")

# Несколько известных имён в чужих колонках указывают на сдвиг.
# Одиночное несовпадение дополнительно проверяется в `_check_columnar`.
COLUMNAR_STRANGERS_TO_REJECT = 2

# Повторный разбор того же листа не должен дублировать предупреждения.
_warned: set[tuple] = set()


def _warn_once(key: tuple, message: str, *args, logger: logging.Logger | None = None) -> None:
    """Пишет предупреждение один раз за запуск в журнал вызывающего модуля."""
    if key in _warned:
        return
    _warned.add(key)
    (logger or log).warning(message, *args)


def _warn_renamed(renamed: list[tuple[int, list[str], set[str]]]) -> None:
    """Регистрирует переименования только там, где подтверждена исходная раскладка колонок."""
    for col, declared, known in renamed:
        _warn_once(
            ("rename", col, tuple(declared)),
            "повторный заголовок: в колонке %s стоит %s, а по главному заголовку там "
            "%s — такого имени нет больше нигде, считаю переименованием и верю "
            "главному заголовку",
            a1_column(col), declared, sorted(known),
        )


def _subgroups_of(declared: list[str], known: set[str]) -> bool:
    """Все имена — «группа/N» одной из групп колонки."""
    bases = []
    for name in declared:
        m = SUBGROUP_RE.fullmatch(name)
        if not m:
            return False
        try:
            bases.append(group_id(m.group(1)))
        except ValueError:
            return False
    return bool(bases) and all(b in known for b in bases)


# «С-926/1»: группа и номер подгруппы.
SUBGROUP_RE = re.compile(r"(.+?)\s*/\s*\d+")


def _check_columnar(
    where: str,
    cells: set[int],
    names_row: list[str],
    groups: list[GroupRef],
    adopt: dict[int, list[str]] | None = None,
    reject: bool = True,
) -> tuple[set[int], str]:
    """Сверяет имена групп в повторном заголовке с основной картой колонок.

    При вставке группы соседние блоки могут сместиться без изменения формата
    ячеек. Проверка возвращает затронутые колонки с объяснением, при `reject`
    отклоняет лист. При совпадении набор колонок пуст.

    Незнакомое имя без признаков сдвига считается переименованием. Приоритет
    у главного заголовка. Если в нём имя отсутствует, `adopt` позволяет взять
    его из повторного заголовка.
    """
    by_column: dict[int, set[str]] = {}
    column_of: dict[str, int] = {}
    for group in groups:
        by_column.setdefault(group.column, set()).add(group.id)
        column_of[group.id] = group.column

    strangers: list[tuple[int, list[str], str, set[str] | None]] = []
    renamed: list[tuple[int, list[str], set[str]]] = []
    here: dict[int, set[str]] = {}
    for col in sorted(cells):
        declared = split_group_names((names_row[col] if col < len(names_row) else "") or "")
        if not declared:
            # Пустая ячейка сама по себе не подтверждает сдвиг.
            continue
        ids = {group_id(name) for name in declared}
        # Старый вариант «СИС(а)-926/1» тоже позволяет распознать перемещение группы.
        here[col] = ids | {group_id(_PREVIOUS_FORM.sub("", name)) for name in declared}
        known = by_column.get(col)
        elsewhere = sorted(gid for gid in here[col] if gid in column_of and column_of[gid] != col)
        if elsewhere:
            strangers.append((col, declared, elsewhere[0], known))
            continue
        if known is None:
            # Имя в повторном заголовке восстанавливает пропуск в основном.
            if adopt is not None:
                adopt.setdefault(col, declared)
            continue
        if ids == known:
            continue
        renamed.append((col, declared, known))

    # «С-926/1» над колонкой С-926 указывает на выделение подгруппы.
    split = {col for col, declared, known in renamed if _subgroups_of(declared, known)}
    renamed = [r for r in renamed if r[0] not in split]

    # Одиночное несовпадение допустимо лишь при дублировании имени в его обычной
    # колонке. Иначе это может быть перестановка двух групп с опечаткой в одном имени.
    swapped = [s for s in strangers if s[2] not in here.get(column_of[s[2]], set())]
    if len(strangers) >= COLUMNAR_STRANGERS_TO_REJECT or swapped:
        col, declared, gid, known = strangers[0]
        there = f"здесь же {sorted(known)}" if known else "здесь в главном заголовке пусто"
        message = (
            f"повторный заголовок в {where}: в колонке {a1_column(col)} стоит {declared}, "
            f"а по главному заголовку {gid!r} живёт в колонке {a1_column(column_of[gid])}, "
            f"{there}; "
            f"таких колонок {len(strangers)}"
        )
        if reject:
            raise SourceFormatChanged(message)
        moved = {col for col, _, _, _ in strangers}
        # Начиная с первого сдвига, незнакомое имя может принадлежать соседней группе.
        # Слева от сдвига сохраняется приоритет главного заголовка.
        start = min(moved)
        moved.update(col for col, _, _ in renamed if col >= start)
        moved.update(split)
        for _, declared, _, _ in strangers:
            moved.update(
                column_of[gid] for gid in map(group_id, declared) if gid in column_of
            )
        # При сдвиге безымянные колонки нельзя надёжно сопоставить с группами.
        moved.update(
            col for col in by_column
            if not split_group_names((names_row[col] if col < len(names_row) else "") or "")
        )
        # В журнал попадают только подтверждённые переименования.
        _warn_renamed([r for r in renamed if r[0] not in moved])
        return moved, message
    _warn_renamed(renamed)
    if split:
        col = min(split)
        message = (
            f"повторный заголовок в {where}: в колонке {a1_column(col)} подгруппы "
            f"{split_group_names((names_row[col] if col < len(names_row) else '') or '')} "
            f"вместо {sorted(by_column[col])}"
        )
        if reject:
            raise SourceFormatChanged(message)
        return split, message
    for col, declared, gid, known in strangers:
        _warn_once(
            ("stranger", col, tuple(declared)),
            "повторный заголовок: в колонке %s стоит %s, а по главному заголовку %r "
            "живёт в колонке %s — одно такое имя считаю опечаткой, не сдвигом",
            a1_column(col), declared, gid, a1_column(column_of[gid]),
        )
    return set(), ""
