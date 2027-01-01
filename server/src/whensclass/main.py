"""Запуск службы через uvicorn whensclass.main:app --host 127.0.0.1 --port 8081.

Нужен один рабочий процесс. Иначе у каждого будет свой планировщик и снимок в памяти.
"""

from __future__ import annotations

import datetime as dt
import logging
import re
import time
import zoneinfo
from contextlib import asynccontextmanager

from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.cron import CronTrigger
from fastapi import FastAPI
from fastapi.middleware.gzip import GZipMiddleware
from starlette.datastructures import Headers

from .api import attestation, native_schedule
from .api.home import accepted_encoding
from .api.routes import router
from .config import settings
from .push.service import Push, load_vapid
from .service.calendar import CalendarSource
from .service.crosscheck import CrossCheck
from .service.exams import ExamsSource
from .service.refresher import Refresher, state_dir
from .service.retakes import RetakesSource
from .storage.snapshot_store import SnapshotStore
from .vk.bot import VkBot

log = logging.getLogger(__name__)


def on_start(scheduler, refresh, zone, first, last, seconds):
    """Ночной перезапуск не должен запускать проверку таблицы."""
    def run():
        if first <= dt.datetime.now(zone).hour <= last:
            refresh()

    scheduler.add_job(run, "date", run_date=dt.datetime.now(zone) + dt.timedelta(seconds=seconds))


def schedule_calendar(scheduler: BackgroundScheduler, calendar: CalendarSource,
                      zone: zoneinfo.ZoneInfo, first: int, last: int) -> None:
    """График обновляется утром и при старте в рабочие часы.

    Ежечасные повторы нужны только после сбоя, так как лимит Google общий с расписанием.
    """
    scheduler.add_job(
        calendar.refresh,
        CronTrigger(timezone=zone, hour=first, minute=23),
        id="calendar",
        max_instances=1,
        coalesce=True,
    )
    scheduler.add_job(
        calendar.refresh_if_failed,
        CronTrigger(timezone=zone, hour=f"{first}-{last}", minute=53),
        id="calendar-retry",
        max_instances=1,
        coalesce=True,
    )
    on_start(scheduler, calendar.refresh, zone, first, last, 45)


def build_state(directory) -> tuple[SnapshotStore, Refresher, Push]:
    """Связывает обновление снимка с рассылкой.

    История имён позволяет сообщить преподавателю об отмене последней пары,
    даже если в новом снимке у него уже нет занятий.
    """
    store = SnapshotStore(directory)
    refresher = Refresher(store, directory)
    push = Push(directory, load_vapid())
    push.known_teacher = store.known_teacher
    refresher.on_update = push.after_refresh
    return store, refresher, push


@asynccontextmanager
async def lifespan(app: FastAPI):
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    # На уровне INFO httpx записывает URL целиком, включая ключ Sheets API.
    logging.getLogger("httpx").setLevel(logging.WARNING)
    directory = state_dir()
    directory.mkdir(parents=True, exist_ok=True)
    # После прерванной записи остаются временные файлы. Свежие ещё может писать мониторинг.
    for tmp in directory.glob(".*.tmp"):
        try:
            if time.time() - tmp.stat().st_mtime > 60 * 60:
                tmp.unlink()
        except OSError:
            pass

    if settings.exit_ssh and not re.fullmatch(r"[^@\s]+@[^:\s]+:\d+", settings.exit_ssh):
        log.error(
            "WHENSCLASS_EXIT_SSH=%r — не вида пользователь@хост:порт: запасной путь к Google "
            "через exit работать не будет", settings.exit_ssh,
        )

    store, refresher, push = build_state(directory)
    app.state.store = store
    app.state.native_schedule = (
        native_schedule.NativeSchedule(directory) if native_schedule.BINARY.is_file() else None
    )
    app.state.refresher = refresher
    app.state.push = push
    retakes = RetakesSource(directory, lambda: store.teachers)
    app.state.retakes = retakes
    exams = ExamsSource(directory, store, push.exam_links)
    app.state.exams = exams
    # В графике группы указаны по имени, а API использует идентификаторы.
    calendar = CalendarSource(
        directory,
        lambda: {g.name: g.id for g in store.snapshot.groups} if store.snapshot else {},
    )
    app.state.calendar = calendar
    refresher.calendar_states = calendar.states

    if store.load():
        log.info("поднял снимок с диска: лист %r", store.snapshot.sheet_title)
        # Перезапуск не должен сбрасывать статус сбоя, пока снимок не обновился.
        refresher.restore_status()

    zone = zoneinfo.ZoneInfo(settings.timezone)
    scheduler = BackgroundScheduler(timezone=zone)

    def cron(**fields) -> CronTrigger:
        # CronTrigger не наследует пояс планировщика. По умолчанию он берёт время сервера.
        return CronTrigger(timezone=zone, **fields)

    first, last = settings.active_hours
    # Общая задача для запуска, проверки листов и повторов исключает параллельный разбор.
    scheduler.add_job(
        refresher.poll,
        cron(hour=f"{first}-{last}", minute="*"),
        id="refresh",
        next_run_time=dt.datetime.now(zone) + dt.timedelta(seconds=1),
        max_instances=1,
        coalesce=True,
        misfire_grace_time=30,
    )
    # В начале каждой минуты проверяются напоминания и службы рассылки.
    # Искать пропавшие группы подписчиков можно только на принятом листе.
    def remind():
        snapshot, _, teachers = store.read_view(include_teachers=bool(push.count()))
        push.remind(snapshot, teachers, fresh=refresher.status == "ok")

    scheduler.add_job(
        remind,
        cron(minute="*", second=2),
        id="push-remind",
        max_instances=1,
        coalesce=True,
    )
    scheduler.start()

    # Лист пересдач меняется редко. Часовой интервал экономит общую квоту Google.
    scheduler.add_job(
        retakes.refresh,
        cron(hour=f"{first}-{last}", minute=7),
        id="retakes",
        max_instances=1,
        coalesce=True,
    )
    on_start(scheduler, retakes.refresh, zone, first, last, 30)

    scheduler.add_job(exams.refresh, cron(hour=f"{first}-{last}", minute=12),
                      id="exams", max_instances=1, coalesce=True)
    on_start(scheduler, exams.refresh, zone, first, last, 35)

    # У календаря отдельное расписание повторных попыток.
    schedule_calendar(scheduler, calendar, zone, first, last)

    # Сверка с листами преподавателей только уведомляет владельца. Она выполняется
    # реже и отдельно от обновления, поскольку загрузка больших листов занимает время.
    crosscheck = CrossCheck(lambda: store.snapshot if refresher.status == "ok" else None, directory)
    scheduler.add_job(
        crosscheck.run,
        cron(hour=f"{first}-{last}/3", minute=37),
        id="crosscheck",
        max_instances=1,
        coalesce=True,
    )

    # Без токена служба не запускает поток бота и не обращается к ВК.
    vk_bot = None
    if settings.vk_token:
        vk_bot = VkBot(store, calendar_states=calendar.states, notice_dir=directory, retakes=retakes)
        vk_bot.start()
        log.info("бот ВК запущен")

    try:
        yield
    finally:
        if app.state.native_schedule is not None:
            app.state.native_schedule.close()
        if vk_bot is not None:
            vk_bot.shutdown()
        scheduler.shutdown(wait=False)
        refresher.stopping()


app = FastAPI(
    title="WhensClass",
    description="Расписание НГОК компактным JSON для виджета на телефоне",
    version="0.1.0",
    lifespan=lifespan,
    # Контракт опубликован в docs/api.md, поэтому автодокументация отключена.
    docs_url=None,
    redoc_url=None,
    openapi_url=None,
)
# Сжатие сокращает мобильный трафик при частых обновлениях.
class NegotiatedGZip(GZipMiddleware):
    async def __call__(self, scope, receive, send):
        if scope["type"] == "http":
            # Маршрут /v2/home сам выбирает кодировку с учётом ограничения на размер ответа.
            if scope["path"].startswith("/v2/home/"):
                await self.app(scope, receive, send)
                return
            encoding = accepted_encoding(Headers(scope=scope).get("accept-encoding", ""))
            headers = [(key, value) for key, value in scope["headers"] if key != b"accept-encoding"]
            headers.append((b"accept-encoding", b"gzip" if encoding == "gzip" else b"identity"))
            scope = {**scope, "headers": headers}
        await super().__call__(scope, receive, send)


app.add_middleware(NegotiatedGZip, minimum_size=500)
app.include_router(router)
app.include_router(attestation.router)
