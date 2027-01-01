"""Атомарная запись файлов состояния."""

from __future__ import annotations

import json
import logging
import os
import pathlib
import tempfile

log = logging.getLogger(__name__)


def write_json(path: pathlib.Path, data: object, indent: int | None = None) -> None:
    """Записывает JSON во временный файл рядом с целевым, затем атомарно заменяет его.

    У службы и мониторинга общие файлы состояния, поэтому каждой записи нужен отдельный
    временный файл. Права 0600 от mkstemp защищают адреса подписок и ключи в push.json.
    """
    fd, name = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as out:
            out.write(json.dumps(data, ensure_ascii=False, indent=indent))
            # Данные должны попасть на диск до замены, иначе при отключении питания
            # на месте push.json может оказаться пустой файл.
            out.flush()
            os.fsync(out.fileno())
        os.replace(name, path)
    except BaseException:
        pathlib.Path(name).unlink(missing_ok=True)
        raise

    # Имя уже заменено. Ошибку синхронизации каталога нельзя выдавать за
    # отказ до замены, иначе читатели памяти и файла разойдутся.
    try:
        directory = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)
    except OSError as exc:
        log.warning("не удалось синхронизировать каталог после записи %s: %s", path.name, exc)
