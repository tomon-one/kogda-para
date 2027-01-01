"""Обновление расписания из таблицы.

Если загрузка или проверка листа не удалась, клиенты продолжают получать последний
принятый снимок. Состояние сбоя рассчитывается отдельно в failing.py.
"""

from __future__ import annotations

import datetime as dt
import logging
import pathlib
import threading
import traceback

import httpx

from ..config import settings
from ..domain.models import ChangedAgainstPrevious, SourceFormatChanged
from ..domain.teachers import build_index
from ..parser.csv_schedule import Limits
from ..parser.native import parse_window
from ..sources import gsheets, sheet_index
from ..sources.sheet_memory import SheetIndex
from ..storage import history
from ..storage.snapshot_store import SnapshotStore
from . import alerts
from .clock import RefreshTimeout, _today, refresh_budget, remaining
from .crosscheck import teacher_evidence
from .failing import CRASHES_TO_ALERT, Failing
from .levers import Levers
from .sheet_watch import SheetWatch
from .telling import Telling

log = logging.getLogger(__name__)


class Refresher(Failing, SheetWatch, Levers, Telling):
    def __init__(self, store: SnapshotStore, state_dir: pathlib.Path):
        self.store = store
        self.state_dir = state_dir
        self._init_failing()
        self._init_watch()
        # Флаг accept-next однократно разрешает принять изменение относительно прежнего
        # снимка (ChangedAgainstPrevious). После принятия листа флаг снимается. Удаление
        # snapshot.json не сбрасывает проверку, поскольку load() загружает snapshot.prev.json.
        self._accept_path = state_dir / "accept-next"
        self._accepting = False
        # Дата без пар у всех групп → время первого обнаружения. Если пары вернулись
        # или служба перезапустилась, отсчёт подтверждения начинается заново.
        self._cleared_since: dict[str, str] = {}
        # Флаг college-editing указывает на правку таблицы колледжем. Статус `editing`
        # действует до принятия листа или истечения EDITING_TTL.
        self._editing_path = state_dir / "college-editing"
        # У экспорта нет ETag, поэтому изменения определяются по хешам прошлой версии.
        self._source_hashes: dict[tuple[str, str | None], str] = {}
        self._recheck = False
        # Листы окна, пропущенные в последнем разборе (заголовок -> почему).
        self._dropped: dict[str, str] = {}
        self._sheets: list[tuple[str, str | None]] | None = None
        # Проверка новых листов может вызвать refresh под той же блокировкой.
        self._lock = threading.RLock()
        # Для уведомлений сайта нужны прежний и новый снимки, их индексы преподавателей
        # и текущая дата колледжа.
        self.on_update = None
        self.calendar_states = None

    def refresh(self, today: dt.date | None = None, force: bool = False) -> bool:
        """Перечитывает таблицу. True, если снимок обновился."""
        with self._lock, refresh_budget(), sheet_index.book_view():
            self._retryable = False
            if settings.freeze:
                self._freeze()
                self._publish_refresh_status()
                return False
            if self._crashes >= CRASHES_TO_ALERT:
                self._fail(
                    f"служба {self._crashes} раза подряд умерла посреди захода — "
                    "скорее всего, разбору не хватило памяти (MemoryMax)",
                    kind="crash",
                )
            self._mark_running()
            alerts.resend()
            try:
                remaining()
                day = today or _today()
                try:
                    return self._refresh(day, force)
                except gsheets.SheetMoved as exc:
                    title, gid, status = exc.args
                    log.warning("лист %r по gid %s не отдаётся (%s) — ищу заново", title, gid, status)
                    retry = {"lost": [(title, gid)]}
                except sheet_index.SheetNotFound:
                    log.warning("листы окна больше не покрывают %s — ищу заново", day)
                    retry = {"lost": self._sheets, "missing": day.isoformat()}
                # Книга изменилась. Первый набор CSV больше не нужен, срок тот же.
                with sheet_index.book_view(reset=True):
                    return self._refresh(day, force=True, retry=retry)
            except RefreshTimeout as exc:
                self._retryable = True
                self._fail(str(exc), kind="fetch")
                return False
            except Exception as exc:
                # Необработанное исключение не должно оставить статус ok и прервать оповещение.
                # В трассировке httpx может быть URL запроса с ключом Sheets API.
                log.error("заход обновления упал:\n%s", sheet_index.hide_key(
                    "".join(traceback.format_exception(exc))))
                self._fail(
                    f"служба споткнулась при обновлении: {type(exc).__name__}: "
                    f"{sheet_index.hide_key(exc)}",
                    kind="error",
                    public=f"служба споткнулась при обновлении: {type(exc).__name__}",
                )
                return False
            finally:
                self._clear_running()
                self._publish_refresh_status()

    def _unchanged(self, today: dt.date) -> bool:
        # Когда принятая версия вернулась, подтверждать удаление занятий уже не нужно.
        self._cleared_since = {}
        old = self.store.snapshot
        coverage = old.coverage if old else None
        if coverage and not (coverage[0] <= today <= coverage[1]):
            self._sheets = None
        self.status = "ok"
        self._recovered()
        return False

    def _refresh(self, today: dt.date, force: bool, retry: dict | None = None) -> bool:
        self.checked_at = dt.datetime.now(dt.UTC)
        texts: list[tuple[str, str | None, str, str]] = []
        # Поиск и разбор используют одну версию листа только в этом заходе.
        downloaded: dict[str, str] = {}
        unavailable: list[tuple[str, str | None, gsheets.SheetTooLarge | httpx.HTTPError]] = []
        try:
            if self._sheets is None or force:
                # Как и в приложении, окно начинается с понедельника. Иначе в воскресенье
                # на границе листов могли бы остаться только данные следующей недели.
                monday = today - dt.timedelta(days=today.weekday())
                self._sheets = None
                self._sheets = sheet_index.resolve_window(
                    monday, settings.window_days + today.weekday(), self.state_dir, deep=force, downloaded=downloaded,
                    **(retry or {}),
                )

            # После отказа по листу преподавателей тот же CSV групп не доказывает восстановление.
            can_skip = not force and not (self._recheck and self.status != "ok")
            same_window = not self._dropped and self._sheets == list(self._source_hashes)
            known = self._source_hashes if can_skip and same_window else {}
            fetched = gsheets.fetch_window(self._sheets, downloaded, known, retry is not None)
            if fetched is None:
                remaining()
                return self._unchanged(today)
            for (title, gid), item in zip(self._sheets, fetched, strict=True):
                if isinstance(item, gsheets.SheetTooLarge):
                    log.warning("следующий лист %r больше предела — пока без него", title)
                elif isinstance(item, httpx.HTTPError):
                    self._retryable |= sheet_index._is_network(item)
                    reason = type(item).__name__
                    if isinstance(item, httpx.HTTPStatusError):
                        reason = f"HTTP {item.response.status_code}"
                    log.warning("следующий лист %r не скачался (%s)", title, reason)
                else:
                    texts.append((title, gid, *item))
                    continue
                unavailable.append((title, gid, item))

            remaining()
            old = self.store.snapshot
            coverage = old.coverage if old else None
            # Если исключённый лист нужен уже сегодня, совпадения хешей недостаточно.
            # Повторный разбор отличит ошибку от ещё не опубликованного расписания.
            needed = bool(self._dropped) and coverage is not None and coverage[1] < today
            today_place = old.places.get(today) if old else None
            if today_place is not None:
                needed |= any(gid == today_place.gid for _, gid, _ in unavailable)
            newly_unavailable = any(title not in self._dropped for title, _, _ in unavailable)
            hashes = {(title, gid): digest for title, gid, _, digest in texts}
            same_sources = list(hashes.items()) == list(self._source_hashes.items())
            if hashes and can_skip and same_sources and not needed and not newly_unavailable:
                return self._unchanged(today)

            window, teachers = self._parse(texts, today, unavailable)
            snapshot = window.snapshot
            remaining()
            if snapshot is None:
                if not window.pending or old is None:
                    reason = ", ".join(window.dropped.values()) or "набор листов пуст"
                    self._fail(f"не нашёл лист на {today}: {reason}", kind="sheet")
                    return False
                log.info("в окне только недописанные будущие листы, держу прежний снимок")
                for title, gid, text, digest in texts:
                    history.archive(self.state_dir, gid, text, digest, rejected=self._dropped.get(title))
                self._source_hashes = hashes
                self.status = "ok"
                self._recovered()
                return False
        except SourceFormatChanged as exc:
            # Сохраняем исходные CSV для диагностики, поскольку колледж может изменить их
            # до проверки. Если известен проблемный лист, причина записывается только для него.
            failed = getattr(exc, "title", None)
            for title, gid, text, digest in texts:
                reason = str(exc) if failed is None or title == failed else None
                history.archive(self.state_dir, gid, text, digest, rejected=reason)
            # Пока снимок остаётся прежним, повторная сверка отклонит ту же правку.
            # После ручной проверки её можно принять через accept-next.
            lever = (
                ". Если по листу видно, что правка законная, — рычаг accept-next "
                "(руководство по серверу, «Когда что-то не так»)"
                if isinstance(exc, ChangedAgainstPrevious)
                else ""
            )
            self._fail(
                f"формат таблицы изменился: {exc}{lever}", kind="format",
                public=f"формат таблицы изменился: {exc}",
            )
            return False
        except sheet_index.SheetNotFound as exc:
            if retry is None and self._sheets:
                # Повторный поиск нужен на случай переноса недели на другой лист.
                raise
            # Отсутствие сегодняшней даты требует такой же диагностики, как ошибка формата.
            for _, gid, text, digest in texts:
                history.archive(self.state_dir, gid, text, digest, rejected=f"не нашёл лист на {today}: {exc}")
            self._fail(f"не нашёл лист на {today}: {exc}", kind="sheet")
            return False
        except gsheets.SheetClosed as exc:
            # Страница входа вместо CSV требует немедленного оповещения о закрытом доступе.
            self._fail(f"таблица колледжа закрыта: {exc}", kind="closed")
            return False
        except (httpx.HTTPError, OSError) as exc:
            self._retryable = sheet_index._is_network(exc)
            # Для ошибок загрузки действует задержка перед оповещением. В публичный ответ
            # передаётся только тип исключения. В тексте httpx может быть URL с параметрами.
            self._fail(
                f"таблица не прочиталась: {exc}", kind="fetch",
                public=f"таблица не прочиталась: {type(exc).__name__}",
            )
            return False

        coverage = snapshot.coverage
        if coverage and not (coverage[0] <= today <= coverage[1]):
            # Поиск листов нужно повторить, если в расписании уже нет сегодняшней даты.
            # Само по себе отсутствие будущих дней в окне повторного поиска не требует.
            log.info(
                "лист %r больше не покрывает %s — пересоберу набор",
                snapshot.sheet_title, today,
            )
            self._sheets = None
            SheetIndex(self.state_dir).shorten(today, list(hashes), snapshot.places)

        before = (old, self.store.teachers) if self.on_update else (None, None)
        try:
            self.store.put(snapshot, dt.datetime.now(dt.UTC), teachers=teachers, encoded=window.encoded)
        except OSError as exc:
            self._fail(
                f"Снимок не записался на диск: {type(exc).__name__}",
                kind="disk",
                public="снимок не записался на диск",
            )
            return False
        self._accepted()
        self._recheck = window.recheck
        self._source_hashes = hashes
        for title, gid, text, digest in texts:
            dropped = self._dropped.get(title)
            history.archive(self.state_dir, gid, text, digest, rejected=dropped)
        self.status = "ok"
        self._recovered()
        self._tell_unread(old, snapshot, today)
        self._tell_bells(old, snapshot)
        self._tell_emptied(window.emptied)
        self._announce(before, snapshot, teachers, today)
        if window.next_rejected:
            name, reason = window.next_rejected
            alerts.notify(
                "next-format",
                f"Следующий лист {name!r} отвергнут, окно пока без него: {reason}. Текущий "
                "принят. Когда тот станет нужен сегодня, отказ станет сбоем.",
            )
        if self._suspicions:
            # Если проверка дала только предупреждения, лист уже доступен клиентам.
            # Для повторных сообщений действует обычный интервал.
            alerts.notify(
                "strangers",
                "Лист принят, но: " + "; ".join(self._suspicions[:2])
                + ". Присмотреться (руководство по серверу, «Когда что-то не так»).",
            )
        log.info(
            "снимок обновлён: лист %r, %d групп, %d пар",
            snapshot.sheet_title, len(snapshot.groups), snapshot.total_lessons(),
        )
        return True

    def _parse(self, texts, today, unavailable):
        cleared_since, self._cleared_since = self._cleared_since, {}
        self._accepting = self._accept_next()
        try:
            window = parse_window(
                texts, today, _limits(), self.store.snapshot, self._accepting, unavailable,
                teacher_evidence(today), self.calendar_states, cleared_since,
            )
            self._dropped = window.dropped
            self._suspicions = window.warnings
            self._cleared_since = window.cleared_since
            if window.error is not None:
                raise window.error
            snapshot = window.snapshot
            # После перезапуска индекс должен собраться по тому же снимку.
            return window, build_index(snapshot) if snapshot is not None else None
        except ValueError as exc:
            raise SourceFormatChanged(f"разбор споткнулся о значение: {exc}") from exc


def _limits() -> Limits:
    return Limits(
        min_groups=settings.min_groups,
        min_dates=settings.min_dates,
        min_lessons=settings.min_lessons,
        max_gap_days=settings.max_gap_days,
        max_days_ahead=settings.max_days_ahead,
    )


def state_dir() -> pathlib.Path:
    return pathlib.Path(settings.state_dir).resolve()
