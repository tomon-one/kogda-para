"""Сведения о последней сборке приложения.

Скрипт публикации записывает метаданные рядом с APK. Приложение сравнивает
номера сборок и предлагает скачать обновление через nginx.
"""

from __future__ import annotations

import json
import logging
import pathlib

log = logging.getLogger(__name__)

LATEST = "latest.json"
# У основной и tested-сборки отдельные каналы обновлений (docs/versions.md).
CHANNELS = {"main": LATEST, "tested": "latest-tested.json"}


def latest_release(state_dir: pathlib.Path, channel: str = "main") -> dict | None:
    """Читает описание последней выложенной сборки канала. None, если её нет."""
    path = state_dir / "apk" / CHANNELS[channel]
    try:
        data = json.loads(path.read_text("utf-8"))
    except (OSError, ValueError) as exc:
        log.debug("описание сборки не прочиталось: %s", exc)
        return None

    required = ("versionCode", "versionName", "file")
    if (not isinstance(data, dict)
            or type(data.get("versionCode")) is not int
            or not 1 <= data["versionCode"] <= 2_147_483_647
            or not all(isinstance(data.get(key), str) and data[key] for key in required[1:])):
        log.warning("в %s неверное описание сборки", path.name)
        return None
    return data
