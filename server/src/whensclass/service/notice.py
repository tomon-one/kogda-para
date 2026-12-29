"""Действующее объявление владельца для приложения и бота."""

import datetime as dt
import json
from pathlib import Path


def read_notice(directory: Path, now: dt.datetime) -> dict[str, str] | None:
    try:
        with (directory / "notice.json").open("rb") as file:
            data = file.read(2049)
        if len(data) > 2048:
            return None
        notice = json.loads(data)
        text = notice["text"].strip()
        until = dt.datetime.fromisoformat(notice["until"])
        if not 1 <= len(text) <= 240 or len(text.encode("utf-8")) > 960:
            return None
        if until.tzinfo is None or until <= now:
            return None
        result = {"text": text, "until": until.astimezone(dt.UTC).isoformat()}
        for field, limit in (("id", 64), ("md", 480)):
            value = notice.get(field)
            if isinstance(value, str) and 1 <= len(value.strip()) <= limit:
                result[field] = value.strip()
        return result
    except (OSError, ValueError, TypeError, KeyError, AttributeError, OverflowError):
        return None
