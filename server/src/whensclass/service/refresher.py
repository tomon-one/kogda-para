"""Обновление расписания из таблицы.

Главное правило: неудачное обновление не должно делать пользователей слепыми.
Если таблица не читается или перестала соответствовать формату, прежний снимок
остаётся в силе, а сервис уходит в состояние stale — показать вчерашнее лучше,
чем показать пустоту.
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
        # Рычаг владельца: следующий лист принять без сверки с прежним
        # снимком (ChangedAgainstPrevious). Файл, а не настройка: разовый, его
        # стирает первый принятый лист (руководство по серверу, «Когда что-то
        # не так»). Убрать snapshot.json не поможет: load() поднимет
        # snapshot.prev.json.
        self._accept_path = state_dir / "accept-next"
        self._accepting = False
        # День, пустой у всех групп, -> когда его впервые увидели таким. Живёт
        # от разбора до разбора: что не подтвердилось, отсчитывается сначала.
        # В памяти: перезапуск начинает час заново — в безопасную сторону.
        self._cleared_since: dict[str, str] = {}
        # Рычаг владельца: колледж правит таблицу, и сбой — не у сервера.
        # Людям — «подождите», а не «сбой» (`editing`); снимается сам, когда
        # лист снова принят, или через EDITING_TTL.
        self._editing_path = state_dir / "college-editing"
        # Хеш текста каждого листа с прошлого удачного разбора: экспорт не
        # отдаёт ETag, «не изменилось» узнаём сами.
        self._source_hashes: dict[tuple[str, str | None], str] = {}
        self._recheck = False
        # Листы окна, пропущенные в последнем разборе (заголовок -> почему).
        self._dropped: dict[str, str] = {}
        self._sheets: list[tuple[str, str | None]] | None = None
        # Слежка за книгой сама вызывает refresh под тем же замком.
        self._lock = threading.RLock()
        # Кому сказать, что снимок сменился: уведомления сайта (push.service).
        # (прежний снимок, его преподаватели, новый, его преподаватели, сегодня)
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
                # Страховка на весь заход: неожиданное исключение, ушедшее в
                # планировщик, молча сорвало бы заход при status ok и без тревоги.
                # Трассировка — без ключа: в цепочке исключений httpx несёт
                # адрес запроса к Sheets API вместе с ?key=.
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
        # Возврат принятой версии отменяет отсчёт стирания.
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
                # С понедельника, как окно приложения: иначе в воскресенье на
                # стыке листов в снимке останется только будущий лист.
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
            # Выпавший из окна лист (отвергнутый или недописанный) стал нужен
            # сегодня — без него окно кончилось вчера. Короткий путь по хешам
            # сказал бы ok: разбор ниже решает, отказ это или «ещё не выложено».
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
            # Самый опасный случай: таблицу переделали. Держим прежнее, а
            # отвергнутый лист кладём в архив с причиной: колледж его скоро
            # переправит, а разбирать инцидент без него нечем. Исправный сосед
            # по окну ложится обычной копией, без чужой причины.
            failed = getattr(exc, "title", None)
            for title, gid, text, digest in texts:
                reason = str(exc) if failed is None or title == failed else None
                history.archive(self.state_dir, gid, text, digest, rejected=reason)
            # Отказ по сверке с прежним залипает, пока колледж не уберёт
            # правку: владельцу — чем его пропустить, если правка законная.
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
                # Вчера эта неделя была здесь, сегодня её могли перенести.
                raise
            # Лист прочитан, но отвергнут воротами «пропал сегодняшний день»:
            # это такая же версия листа, как отвергнутая по формату, и
            # разбирать инцидент без неё нечем.
            for _, gid, text, digest in texts:
                history.archive(self.state_dir, gid, text, digest, rejected=f"не нашёл лист на {today}: {exc}")
            self._fail(f"не нашёл лист на {today}: {exc}", kind="sheet")
            return False
        except gsheets.SheetClosed as exc:
            # Страница входа вместо CSV: таблицу закрыли. Это не формат и не
            # сеть (само не пройдёт) — сказать сразу и прямо.
            self._fail(f"таблица колледжа закрыта: {exc}", kind="closed")
            return False
        except (httpx.HTTPError, OSError) as exc:
            self._retryable = sheet_index._is_network(exc)
            # Сетью считается только сеть: прочее ловит страховка в refresh()
            # и говорит сразу, а не тревогой через полчаса.
            # Наружу — только тип: в тексте httpx приводит адрес запроса с
            # параметрами, а /v1/meta открыт всем.
            self._fail(
                f"таблица не прочиталась: {exc}", kind="fetch",
                public=f"таблица не прочиталась: {type(exc).__name__}",
            )
            return False

        coverage = snapshot.coverage
        if coverage and not (coverage[0] <= today <= coverage[1]):
            # Сегодняшний день вышел за край листа — набор листов пора
            # пересобрать. То, что окно шире листа, поводом не считаем:
            # следующий лист ищется утром, чтобы не выгружать книгу впустую.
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
            # Лист принят, но похож на сдвиг, которого признак соседа не увидел.
            # Раз в шесть часов, как всё.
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
