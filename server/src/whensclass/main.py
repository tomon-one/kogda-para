"""Точка входа сервиса.

    uvicorn whensclass.main:app --host 127.0.0.1 --port 8081

Ровно один рабочий процесс: планировщик и разобранный снимок живут в памяти,
делить их между процессами незачем.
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
from .service.bells import BELLS
from .service.calendar import CalendarSource
from .service.exams import ExamsSource
from .service.crosscheck import CrossCheck
from .service.refresher import Refresher, state_dir
from .service.retakes import RetakesSource
from .storage.snapshot_store import SnapshotStore
from .vk.bot import VkBot

log = logging.getLogger(__name__)


def before_each_lesson(minutes: int) -> list[tuple[str, tuple[int, int]]]:
    """Во сколько обновляться перед каждой парой: за `minutes` до звонка."""
    out: list[tuple[str, tuple[int, int]]] = []
    for number, (start, _) in sorted(BELLS.items()):
        hour, minute = (int(x) for x in start.split(":"))
        total = hour * 60 + minute - minutes
        if total < 0:
            continue
        out.append((number, (total // 60, total % 60)))
    return out


def schedule_calendar(scheduler: BackgroundScheduler, calendar: CalendarSource,
                      zone: zoneinfo.ZoneInfo, first: int, last: int) -> None:
    """Заходы календарного графика: раз в сутки утром и раз при старте.

    График меняется редко, а каждая выгрузка листа приближает отказ Google и
    для расписания, поэтому обычный заход один в сутки. Повтор каждый час —
    только пока чтение не удалось (`refresh_if_failed`).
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
    scheduler.add_job(calendar.refresh, "date",
                      run_date=dt.datetime.now(zone) + dt.timedelta(seconds=45))


def build_state(directory) -> tuple[SnapshotStore, Refresher, Push]:
    """Снимок, обновление и рассылка, связанные между собой.

    Рассылке нужна память о прежних преподавателях: без неё почасовик, у
    которого пару отдали замене, не получит «убрали» — на сайте, в отличие от
    приложения, — а обновление зовёт рассылку после каждого нового снимка.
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
    # httpx пишет каждый запрос целиком, вместе со строкой параметров, а в
    # обращении к Sheets API туда входит ключ. Журнал службы лежит на общей
    # машине и уезжает в journald надолго. Оставляем от httpx предупреждения.
    logging.getLogger("httpx").setLevel(logging.WARNING)
    directory = state_dir()
    directory.mkdir(parents=True, exist_ok=True)
    # Запись, оборванную остановкой, выдаёт временный файл рядом (у снимка — до
    # 12 МБ). Свежие не трогать: их может писать канарейка.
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
    # Имена групп в листе графика — id в расписании: график отдаётся по id.
    calendar = CalendarSource(
        directory,
        lambda: {g.name: g.id for g in store.snapshot.groups} if store.snapshot else {},
    )
    app.state.calendar = calendar
    refresher.calendar_states = calendar.states

    if store.load():
        log.info("поднял снимок с диска: лист %r", store.snapshot.sheet_title)
        # Лежали до перезапуска — лежим и после: снимок тот же прежний.
        refresher.restore_status()

    zone = zoneinfo.ZoneInfo(settings.timezone)
    scheduler = BackgroundScheduler(timezone=zone)

    def cron(**fields) -> CronTrigger:
        # Пояс планировщика к триггеру не переходит: без своего CronTrigger
        # считает часы по поясу машины, и на UTC заходы днём молчали бы.
        return CronTrigger(timezone=zone, **fields)

    first, last = settings.active_hours
    scheduler.add_job(
        refresher.refresh,
        cron(hour=f"{first}-{last}", minute=f"*/{settings.refresh_minutes}"),
        id="refresh",
        max_instances=1,
        coalesce=True,
    )
    # Ночью ищем лист заново: как раз тогда появляется следующая половина месяца.
    scheduler.add_job(
        lambda: refresher.refresh(force=True),
        cron(hour=3, minute=30),
        id="reindex",
    )

    # И между делом поглядываем, не появился ли лист новее. Ночного поиска
    # мало: неделю выкладывают среди дня, а узнать об этом лучше в тот же
    # час — переход между листами это самое опасное место в службе.
    scheduler.add_job(
        refresher.look_for_new_sheet,
        cron(hour=f"{first}-{last}", minute="*/30"),
        id="watch-sheets",
        max_instances=1,
        coalesce=True,
    )

    # Отдельный заход перед каждой парой: расписание правят и за десять минут
    # до звонка, а как раз в этот момент в него и смотрят.
    for number, moment in before_each_lesson(settings.refresh_before_lesson_minutes):
        scheduler.add_job(
            refresher.refresh,
            cron(hour=moment[0], minute=moment[1]),
            id=f"before-lesson-{number}",
            max_instances=1,
            coalesce=True,
        )
    # Напоминания о паре для сайта: раз в минуту, в начале минуты. Там же —
    # тревога о службах рассылки и пропавшие группы подписчиков (только при
    # ok: на отвергнутом листе «группы нет» было бы неправдой).
    scheduler.add_job(
        lambda: push.remind(store.snapshot, store.teachers if push.count() else None,
                            fresh=refresher.status == "ok"),
        cron(minute="*", second=2),
        id="push-remind",
        max_instances=1,
        coalesce=True,
    )
    scheduler.start()

    # Первый заход сразу, чтобы сервис не стоял пустым до ближайшего часа.
    scheduler.add_job(refresher.refresh, "date",
                      run_date=dt.datetime.now(zone) + dt.timedelta(seconds=1))

    # Лист пересдач меняется редко: раз в час хватает, а лишние запросы к
    # Google приближают его отказ «429» и для расписания.
    scheduler.add_job(
        retakes.refresh,
        cron(hour=f"{first}-{last}", minute=7),
        id="retakes",
        max_instances=1,
        coalesce=True,
    )
    scheduler.add_job(retakes.refresh, "date",
                      run_date=dt.datetime.now(zone) + dt.timedelta(seconds=30))

    scheduler.add_job(exams.refresh, cron(hour=f"{first}-{last}", minute=12),
                      id="exams", max_instances=1, coalesce=True)
    scheduler.add_job(exams.refresh, "date", run_date=dt.datetime.now(zone) + dt.timedelta(seconds=35))

    # Календарный график меняется редко: раз в сутки утром, раз при старте и
    # повтор каждый час, пока не прочитается: каждая лишняя выгрузка листа
    # приближает отказ Google и для расписания.
    schedule_calendar(scheduler, calendar, zone, first, last)

    # Сверка с листами преподавателей: раз в три часа, в стороне от обновления —
    # только тревога владельцу, ответы клиентам она не меняет. Листы большие,
    # Google выгружает их подолгу, а частые выгрузки он встречает ответом 429.
    crosscheck = CrossCheck(lambda: store.snapshot if refresher.status == "ok" else None, directory)
    scheduler.add_job(
        crosscheck.run,
        cron(hour=f"{first}-{last}/3", minute=37),
        id="crosscheck",
        max_instances=1,
        coalesce=True,
    )

    # Бот ВКонтакте: отдельный поток, живёт, пока есть токен. Без него —
    # обычный сервис, без лишнего потока и без обращений к VK.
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
    # Автодокументация наружу не нужна: контракт — docs/api.md, а /docs и
    # /openapi.json расписали бы всем поверхность службы.
    docs_url=None,
    redoc_url=None,
    openapi_url=None,
)
# Ответы небольшие, но телефон часто сидит на мобильном интернете.
class NegotiatedGZip(GZipMiddleware):
    async def __call__(self, scope, receive, send):
        if scope["type"] == "http":
            # v2 сам выбирает кодировку и укладывает страницу в лимит.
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
