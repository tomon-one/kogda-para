"""Автономный запуск бота. Снимки и справочники обновляет только служба."""

import signal
from pathlib import Path
from threading import Event

from ..config import settings
from ..service.calendar import CalendarSource
from ..service.retakes import RetakesSource
from ..storage.snapshot_store import SnapshotStore
from .bot import VkBot


def main(directory: Path) -> None:
    if not settings.vk_token:
        return
    stop = Event()
    for sig in (signal.SIGINT, signal.SIGTERM):
        signal.signal(sig, lambda *_: stop.set())
    store = SnapshotStore(directory)
    calendar = CalendarSource(directory)
    retakes = RetakesSource(directory)
    versions = {}

    def update():
        for path, target in ((store.path, store), (calendar.path, calendar), (retakes.path, retakes)):
            try:
                stat = path.stat()
            except FileNotFoundError:
                if target is store and store.snapshot is None:
                    store.load()
                continue
            stamp = stat.st_ino, stat.st_mtime_ns
            if versions.get(path) == stamp:
                continue
            if target is store:
                if not store.load():
                    continue
            else:
                payload = type(target)(directory).payload
                if payload is None:
                    continue
                target.payload = payload
            versions[path] = stamp

    update()
    bot = VkBot(store, stop, calendar_states=calendar.states, notice_dir=directory, retakes=retakes)
    bot.start()
    try:
        while not stop.wait(5):
            update()
    finally:
        bot.shutdown()


if __name__ == "__main__":
    main(Path(settings.state_dir).resolve())
