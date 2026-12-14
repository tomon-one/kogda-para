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
        return {"text": text, "until": until.astimezone(dt.UTC).isoformat()}
    except (OSError, ValueError, TypeError, KeyError, AttributeError, OverflowError):
        return None
