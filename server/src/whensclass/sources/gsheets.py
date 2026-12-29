"""Загрузка через Rust и общая для всех листов пауза после ответа 429."""

from __future__ import annotations

import hashlib
import json
import logging
import re
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path

import httpx

from ..config import settings
from ..domain.models import SheetNotFound, SourceFormatChanged
from ..parser import native
from ..service.clock import RefreshTimeout, remaining

log = logging.getLogger(__name__)

_pause_until = 0.0


def _pause_file() -> Path:
    return Path(settings.state_dir) / "sheets-pause.json"


def throttled() -> bool:
    """Общая пауза службы и утренней проверки после 429."""
    if time.monotonic() < _pause_until:
        return True
    try:
        until = int(_pause_file().read_text("ascii"))
    except (OSError, ValueError):
        return False
    return 0 < until - time.time_ns() // 1_000_000 <= 30 * 60 * 1000


# Разбору нужно в несколько раз больше памяти, чем весит исходный лист.
MAX_SHEET_CHARS = 20_000_000


class SheetTooLarge(SourceFormatChanged):
    """Лист больше MAX_SHEET_CHARS: не разбирается, прежний снимок в силе."""

    def __init__(self, message: str, title: str | None) -> None:
        super().__init__(message)
        self.title = title


class SheetClosed(Exception):
    """Вместо CSV пришла веб-страница: таблицу закрыли или она просит входа.

    Это не «формат таблицы»: разборщику страница не нужна, а в архив она не
    ложится как отвергнутый лист.
    """


@dataclass(frozen=True)
class SheetInfo:
    """Лист книги по Sheets API. Без ключа список листов не взять: выгрузка
    книги в xlsx gid не даёт, а лист читается только по gid."""

    title: str
    gid: str | None = None
    hidden: bool = False


_EXPORT = "https://docs.google.com/spreadsheets/d"
_API = "https://sheets.googleapis.com/v4/spreadsheets"


def _exchange(url: str, **params) -> tuple[dict, memoryview]:
    if throttled():
        raise httpx.TransportError("пауза после ответа Google 429")
    budget = remaining() if "lookup" in params else remaining(settings.http_timeout * 2 + 60)
    data = {
        "url": url, "pause_file": str(_pause_file()), **params,
        "user_agent": settings.user_agent, "max_chars": MAX_SHEET_CHARS,
        "budget": budget, "http_timeout": settings.http_timeout,
        "exit": {
            "address": settings.exit_ssh, "identity": settings.exit_key, "known_hosts": settings.exit_known_hosts,
        } if settings.exit_ssh else None,
    }
    # Один срок на перенаправления, чтение и запасной путь. Ключ только в stdin.
    try:
        run = subprocess.run(
            [native.BINARY, "--fetch"], input=json.dumps(data, ensure_ascii=False).encode(), capture_output=True,
            # Дать загрузчику завершить ssh по общему дедлайну до аварийной остановки.
            check=True, timeout=budget + 1,
        )
    except subprocess.TimeoutExpired as exc:
        remaining()
        raise httpx.ReadTimeout("вышло время загрузки таблицы") from exc
    except (OSError, subprocess.CalledProcessError) as exc:
        raise OSError("загрузчик Google Sheets недоступен") from exc

    remaining()
    end = run.stdout.index(b"\n")
    return json.loads(run.stdout[:end]), memoryview(run.stdout)[end + 1:]


def _check(result: dict, url: str, gid=None, title=None, *, api=False) -> None:
    global _pause_until
    error = result.get("error")
    if "retry_ms" in result:
        _pause_until = time.monotonic() + result["retry_ms"] / 1000
        if result.get("saved") is False:
            log.warning("не удалось сохранить паузу после 429")
    if error == "paused":
        raise httpx.TransportError("пауза после ответа Google 429")
    if error == "deadline":
        raise RefreshTimeout("вышло время обновления расписания")
    if error == "http":
        code = result["status"]
        request = httpx.Request("GET", url)
        label = "Sheets API (key=***)" if api else "Google"
        raise httpx.HTTPStatusError(
            f"{label} ответил {code}", request=request, response=httpx.Response(code, request=request)
        )
    if error == "timeout":
        raise httpx.ReadTimeout("Google не ответил вовремя")
    if error == "network":
        raise httpx.ConnectError("не удалось загрузить таблицу Google")
    if error == "too_large":
        raise SheetTooLarge(f"лист {title or gid} больше {MAX_SHEET_CHARS} знаков", title)
    if error == "closed":
        raise SheetClosed(f"по gid {gid} пришла веб-страница вместо CSV")
    if error:
        raise ValueError("неверный ответ Google Sheets")
    if result.get("fallback"):
        log.warning("Google не ответил напрямую — взято через exit")


def search_sheets(index, downloaded, *, repairing: bool, **lookup) -> dict:
    url = f"{_EXPORT}/{settings.spreadsheet_id}/export"
    result, body = _exchange(url, lookup={"known": index.known, **lookup})
    offset = 0
    for gid, size in result.get("exports", ()):
        if size <= 0 or offset + size > len(body):
            raise ValueError("неполный ответ поиска листов")
        downloaded[gid] = str(body[offset:offset + size], "utf-8")
        offset += size
    if offset != len(body):
        raise ValueError("лишние данные в ответе поиска листов")
    # При замене вкладки новые границы сохраняем только после успешного поиска.
    # Иначе следующая попытка уже не узнает о пропущенной неделе.
    if "known" in result and result["known"] != index.known:
        index.known = result["known"]
        if not repairing:
            index.save()
    try:
        _check(result, url, result.get("gid"))
        if "unread" in result:
            raise SheetNotFound(
                f"лист на {result['day']} не нашёлся, а до "
                + ", ".join(repr(title) for title in result["unread"])
                + " добраться не вышло"
            )
    except (SheetNotFound, httpx.HTTPError):
        # При переносе недели известный префикс окна ещё не содержит замену.
        if not result.get("selected") or (repairing and lookup["selected"]):
            raise
        log.info("следующий лист недоступен, отдаём найденные недели")
    return result


class SheetMoved(Exception):
    """Сохранённый gid больше не открывается. Нужен свежий список листов."""


def fetch_window(
    sheets: list[tuple[str, str | None]], downloaded: dict[str, str],
    known: dict[tuple[str, str | None], str], retried: bool,
) -> list[tuple[str, str] | httpx.HTTPError | SheetTooLarge] | None:
    """Возвращает всё окно или None, если все принятые листы совпали."""
    if len(sheets) == 1 and sheets[0][1] not in downloaded:
        title, gid = sheets[0]
        try:
            if digest := known.get(sheets[0]):
                text = fetch_sheet_csv(gid=gid, title=title or None, if_digest=digest)
                if text is None:
                    return None
            else:
                text = fetch_sheet_csv(gid=gid, title=title or None)
        except httpx.HTTPStatusError as exc:
            if not retried and exc.response.status_code in (400, 404):
                raise SheetMoved(title, gid, exc.response.status_code) from exc
            raise
        return [(text, hashlib.sha256(text.encode()).hexdigest())]

    # Лист из поиска не запрашиваем снова: за это время его могли отредактировать.
    cached = {gid: (text, hashlib.sha256(text.encode()).hexdigest())
              for _, gid in sheets if (text := downloaded.get(gid)) is not None}
    window = [None if gid in cached else (gid, known.get((name, gid))) for name, gid in sheets]
    if not any(window):
        return [cached[gid] for _, gid in sheets]
    url = f"{_EXPORT}/{settings.spreadsheet_id}/export"
    try:
        result, body = _exchange(url, window=window, retried=retried)
        title, gid = sheets[result.get("index", 0)]
        _check(result, url, gid, title)
    except httpx.TransportError as exc:
        if window[0] is not None:
            raise
        exc = exc.with_traceback(None)
        return [cached.get(gid, exc) for _, gid in sheets]
    if "rescan" in result:
        title, gid = sheets[result["rescan"]]
        raise SheetMoved(title, gid, result["cause"]["status"])
    offset = 0
    values = []
    for (title, gid), item in zip(sheets, result["items"], strict=True):
        if gid in cached:
            values.append(cached[gid])
            continue
        try:
            _check(item, url, gid, title)
        except (httpx.HTTPError, SheetTooLarge) as exc:
            # Трассировка удерживает весь буфер CSV до следующей сборки мусора.
            values.append(exc.with_traceback(None))
            continue
        if not result["unchanged"]:
            end = offset + item["length"]
            values.append((str(body[offset:end], "utf-8"), item["digest"]))
            offset = end
    if offset != len(body):
        raise ValueError("неполный ответ загрузчика расписания")
    return None if result["unchanged"] else values


def fetch_sheet_csv(
    gid: str | None = None, title: str | None = None, *, if_digest: str | None = None,
) -> str | None:
    """Забирает лист сырым CSV — `export?format=csv&gid=`.

    Только по gid. gviz (`/gviz/tq`) умеет и по имени, но это не выгрузка, а
    «визуализация»: он типизирует колонку по большинству значений и
    выбрасывает текст из «числовых» — из колонок аудиторий пропадают ссылки на
    вебинар, «онлайн», «55/1», спортзалы (945 ячеек в 62 колонках из 171). Ещё
    он схлопывает шапку и выбрасывает пустые строки, так что номера строк врут,
    а по неизвестному имени отдаёт первую вкладку кодом 200. Сырой экспорт
    отдаёт ячейки как есть, по несуществующему gid — 400; шапку «столбиком»
    собирает `export.collapse_export`.

    При совпадении с if_digest загрузчик возвращает None без передачи текста.
    """
    if not gid:
        raise ValueError(
            f"лист {title!r} без gid не прочитать: сырой экспорт знает только gid "
            "(нужен ключ Sheets API или WHENSCLASS_SHEET_GID)"
        )
    url = f"{_EXPORT}/{settings.spreadsheet_id}/export"
    result, body = _exchange(url, gid=gid, if_digest=if_digest)
    _check(result, url, gid, title)
    return None if if_digest and result.get("unchanged") else str(body, "utf-8")


def hide_key(error: object) -> str:
    """Убирает ключ из адресов в сообщениях об ошибках перед записью в журнал."""
    return re.sub(r"key=[^&\s]+", "key=***", str(error))


def list_sheets_via_api(key: str) -> list[SheetInfo]:
    """Список листов через Sheets API. Даёт настоящие gid и полные имена."""
    url = f"{_API}/{settings.spreadsheet_id}"
    result, data = _exchange(url, key=key)
    _check(result, url, api=True)
    return [SheetInfo(**item) for item in json.loads(bytes(data))]
