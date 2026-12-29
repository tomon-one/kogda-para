"""Архив сырых листов: каждая версия, которую видела служба.

Колледж правит лист дальше, и к разбору отказа той версии уже ни у кого нет.
Поэтому текст листа складывается сюда при каждом изменении, а отвергнутый —
с текстом ошибки рядом. Из архива делаются фикстуры и прогон истории:
«поправили разборщик — не перестал ли он принимать вчерашний лист».

Срок хранения — 90 дней. Принятый и отвергнутый листы сохраняются отдельно.
"""

from __future__ import annotations

import datetime as dt
import json
import logging
import os
import pathlib

from ..parser import native
from ..service.clock import RefreshTimeout

log = logging.getLogger(__name__)


def archive(
    state_dir: pathlib.Path,
    gid: str | None,
    text: str,
    digest: str,
    rejected: str | None = None,
    now: dt.datetime | None = None,
) -> pathlib.Path | None:
    """Кладёт лист в архив, если такого содержимого там ещё нет."""
    # Не кодируем весь лист и не запускаем процесс ради уже записанной версии.
    # Окончательная проверка перед записью остаётся у Rust.
    gid = gid or "no-gid"
    root = state_dir / "history"
    folder = root / gid
    ending = f"-{digest[:8]}{'-rejected' if rejected is not None else ''}.csv.gz"
    try:
        if gid != ".." and folder.name == gid and not root.is_symlink() and not folder.is_symlink():
            with os.scandir(folder) as files:
                if any(f.name.endswith(ending) and f.is_file(follow_symlinks=False) for f in files):
                    return None
    except OSError:
        pass  # Новый каталог создаётся при записи.
    csv = text.encode()
    header = {
        "size": len(csv),
        "gid": gid, "digest": digest, "rejected": rejected,
        "stamp": (now or dt.datetime.now()).strftime("%Y-%m-%d-%H%M"),
    }
    # Отдельная первая строка оставляет сам CSV без перекодирования в JSON.
    data = json.dumps(header).encode() + b"\n" + csv
    del csv
    try:
        run = native._run(native.BINARY, ["--archive", state_dir], data)
        path = json.loads(run.stdout)
        return pathlib.Path(path) if path else None
    except (native.ParserUnavailable, RefreshTimeout, ValueError) as exc:
        log.warning("архив листа не записался: %s", exc)
        return None
