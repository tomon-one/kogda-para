"""Запись файлов состояния целиком или никак."""

from __future__ import annotations

import json
import logging
import os
import pathlib
import tempfile

log = logging.getLogger(__name__)


def write_json(path: pathlib.Path, data: object, indent: int | None = None) -> None:
    """JSON — во временный файл рядом и переименованием на место: читатель и
    перезапуск посреди записи не увидят половину файла.

    Временный — свой у каждой записи: служба и канарейка пишут одни файлы, и с
    общим именем `*.tmp` одна усекала бы файл, который другая переименовывает.
    Права — 0600, как у mkstemp: в push.json адреса подписок и их ключи, а
    машина общая.
    """
    fd, name = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as out:
            out.write(json.dumps(data, ensure_ascii=False, indent=indent))
            # На диск до замены: после обрыва питания иначе на месте файла
            # мог оказаться пустой — и подписки (push.json) пропали бы молча.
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
