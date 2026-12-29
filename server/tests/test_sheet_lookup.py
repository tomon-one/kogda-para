"""Поиск листа: чем «колледж не выложил» отличается от «мы не посмотрели».

Снаружи эти два случая выглядят одинаково — расписания на сегодня нет, — но
говорить о них приложение должно по-разному. Взять в обоих случаях ближайший
известный лист при `ok` значит сказать «расписание ещё не опубликовано» —
утверждение о колледже, которое мы в тот момент проверить не могли.

Разница решается одним признаком: добрались ли мы до содержимого кандидатов.
"""

import datetime as dt
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest

from whensclass.domain.models import SheetTooSmall, SourceFormatChanged
from whensclass.sources import sheet_index as si
from whensclass.sources import sheet_memory
from whensclass.sources.gsheets import SheetInfo

DAY = dt.date(2026, 9, 14)


def visible(*titles):
    return [
        SheetInfo(title=title, gid=str(number), hidden=False)
        for number, title in enumerate(titles, 1)
    ]


def serve_csv(google, fetch):
    def reply(request):
        gid = parse_qs(urlsplit(request.path).query)["gid"][0]
        text = fetch(gid)
        return httpx.Response(200, text=text) if isinstance(text, str) else text

    google.reply = reply


def setup_lookup(monkeypatch, google, sheets, behaviour):
    """Подменяет книгу и чтение листов.

    `behaviour` — что делает каждый лист: пара дат (покрытие), класс исключения
    или None, если лист не отдаёт содержимого вовсе.
    """
    monkeypatch.setattr(si, "list_sheets", lambda: sheets)
    monkeypatch.setattr(si.settings, "min_groups", 3)

    names = {sheet.gid: sheet.title for sheet in sheets}

    def fetch(gid):
        outcome = behaviour[names[gid]]
        if outcome is None:
            return ""
        if outcome is SourceFormatChanged:
            return "неизвестный формат"
        if outcome is SheetTooSmall:
            return groups_csv(DAY, DAY, DAY - dt.timedelta(days=1))
        if outcome is si.gsheets.SheetClosed:
            return httpx.Response(200, text="<html>Вход</html>")
        if outcome in (ConnectionError, httpx.ConnectError):
            return None
        if outcome is RuntimeError:
            return httpx.Response(403)
        first, last = map(dt.date.fromisoformat, outcome)
        return groups_csv(first, last, last)

    serve_csv(google, fetch)


def groups_csv(first, last, filled_to, *, partial=0, groups=3):
    """Все группы с парами до filled_to. После него расписание есть у части групп."""
    rows = [",," + ",".join(f"Дисциплина Преподаватель А-{n},,,Ауд." for n in range(1, groups + 1))]
    day = first
    while day <= last:
        if day.weekday() != 6:
            count = groups if day <= filled_to else int(partial)
            rows.extend([f"{day:%d.%m.%Y},1," + ",,,,".join(["Рисунок"] * count), ",9-00-10.30"])
        day += dt.timedelta(days=1)
    return "\n".join(rows)


def test_all_sheets_read_and_none_covers_the_day(tmp_path, monkeypatch, google):
    """Прочитали всё, ни один лист не покрывает день — колледж не выложил.

    Это не поломка: между листами есть воскресенье, а новую неделю выкладывают
    когда захотят. Берём ближайший известный и молчим.
    """
    sheets = visible("расписание групп 01.-05.09")
    setup_lookup(monkeypatch, google, sheets, {"расписание групп 01.-05.09": ("2026-09-02", "2026-09-12")})

    title, _ = si.resolve_for(DAY, tmp_path)

    assert title == "расписание групп 01.-05.09"


def test_nearest_sheet_uses_the_export_just_checked(tmp_path, monkeypatch, google):
    """Между неделями выбранный лист не должен меняться между поиском и разбором."""
    sheets = visible("расписание групп А", "расписание групп Б")
    setup_lookup(monkeypatch, google, sheets, {
        sheets[0].title: ("2026-09-10", "2026-09-12"),
        sheets[1].title: ("2026-09-21", "2026-09-26"),
    })
    downloaded = {}
    title, gid = si.resolve_for(DAY, tmp_path, downloaded=downloaded)
    assert (title, gid) == (sheets[1].title, "2")
    assert si.read_sheet(downloaded, gid, title) == groups_csv(
        dt.date(2026, 9, 21), dt.date(2026, 9, 26), dt.date(2026, 9, 26),
    )
    assert len(google.requests) == 2


def test_unreachable_sheet_breaks_the_lookup(tmp_path, monkeypatch, google):
    """До листа не добрались — молчать нельзя, даже если есть чем прикрыться."""
    sheets = visible("расписание групп 01.-05.09", "расписание групп 14.-19.09")
    setup_lookup(
        monkeypatch, google,
        sheets,
        {
            "расписание групп 01.-05.09": ("2026-09-02", "2026-09-12"),
            "расписание групп 14.-19.09": RuntimeError,
        },
    )

    with pytest.raises(LookupError, match="добраться не вышло"):
        si.resolve_for(DAY, tmp_path)


def test_sheet_unread_only_by_network_is_a_network_failure(tmp_path, monkeypatch, google):
    """Сеть легла в момент поиска: это сетевой сбой с получасом льготы, а не
    «лист не нашёлся» со stale сразу."""
    sheets = visible("расписание групп 01.-05.09", "расписание групп 14.-19.09")
    setup_lookup(
        monkeypatch, google,
        sheets,
        {
            "расписание групп 01.-05.09": ("2026-09-02", "2026-09-12"),
            "расписание групп 14.-19.09": httpx.ConnectError,
        },
    )
    with pytest.raises(httpx.ConnectError):
        si.resolve_for(DAY, tmp_path)


def test_sheet_without_content_counts_as_unreachable(tmp_path, monkeypatch, google):
    """Пустой ответ — тоже «не посмотрели», а не «посмотрели и не подошло»."""
    sheets = visible("расписание групп 01.-05.09", "расписание групп 14.-19.09")
    setup_lookup(
        monkeypatch, google,
        sheets,
        {
            "расписание групп 01.-05.09": ("2026-09-02", "2026-09-12"),
            "расписание групп 14.-19.09": None,
        },
    )

    with pytest.raises(LookupError):
        si.resolve_for(DAY, tmp_path)


def test_group_sheet_that_stopped_parsing_is_alarming(tmp_path, monkeypatch, google):
    """Лист групп, переставший разбираться, — тревога, а не честный отказ.

    Либо колледж переделал формат, либо мы разучились его читать. И то и другое
    значит, что расписания у нас может не быть по нашей вине.
    """
    sheets = visible("расписание групп 01.-05.09", "расписание групп 14.-19.09")
    setup_lookup(
        monkeypatch, google,
        sheets,
        {
            "расписание групп 01.-05.09": ("2026-09-02", "2026-09-12"),
            "расписание групп 14.-19.09": SourceFormatChanged,
        },
    )

    with pytest.raises(LookupError):
        si.resolve_for(DAY, tmp_path)


def test_calendar_that_is_not_a_schedule_is_not_alarming(tmp_path, monkeypatch, google):
    """А календарный график отказом не тревожит: он и не должен разбираться.

    В книге сотня листов, и добрая часть кандидатов по имени — не расписание
    групп вовсе. Считать каждый такой отказ поломкой значит выть постоянно.
    """
    sheets = visible("Календарный график 2026-2027г.", "расписание групп 01.-05.09")
    setup_lookup(
        monkeypatch, google,
        sheets,
        {
            "Календарный график 2026-2027г.": SourceFormatChanged,
            "расписание групп 01.-05.09": ("2026-09-02", "2026-09-12"),
        },
    )

    title, _ = si.resolve_for(DAY, tmp_path)

    assert title == "расписание групп 01.-05.09"


def test_covering_sheet_wins_over_earlier_trouble(tmp_path, monkeypatch, google):
    """Нашли покрывающий лист — тревожиться не о чем, даже если по пути споткнулись.

    Расписание у человека будет правильное, а значит поломки для него нет.
    """
    sheets = visible("расписание групп 06.-12.09", "расписание групп 14.-19.09")
    setup_lookup(
        monkeypatch, google,
        sheets,
        {
            "расписание групп 06.-12.09": ConnectionError,
            "расписание групп 14.-19.09": ("2026-09-14", "2026-09-26"),
        },
    )

    title, _ = si.resolve_for(DAY, tmp_path)

    assert title == "расписание групп 14.-19.09"


def test_miss_is_remembered_and_not_rescanned_every_refresh(tmp_path, monkeypatch, google):
    """За краем покрытия «листа нет» помнится два часа, а не проверяется каждые
    20 минут заново по всем кандидатам; глубокий поиск (ночью и при новом
    имени в книге) идёт мимо этой памяти."""
    setup_lookup(monkeypatch, google, visible("расписание групп 01.-05.09"),
                 {"расписание групп 01.-05.09": ("2026-09-01", "2026-09-05")})
    fetched = google.requests

    si.resolve_for(DAY, tmp_path)  # ближайший известный — прошлый лист
    assert len(fetched) == 1
    si.resolve_for(DAY, tmp_path)
    assert len(fetched) == 1, "второй заход в пределах двух часов — без скачивания"
    si.resolve_for(DAY, tmp_path, deep=True)
    assert len(fetched) == 2, "глубокий поиск идёт в сеть всегда"


def test_unreadable_candidate_is_not_remembered_as_a_miss(tmp_path, monkeypatch, google):
    """«Не добрались» — не то же, что «листа нет»: такое повторяем на каждом заходе."""
    setup_lookup(monkeypatch, google, visible("расписание групп 14.-19.09"),
                 {"расписание групп 14.-19.09": RuntimeError})
    for _ in range(2):
        with pytest.raises(si.SheetNotFound, match="добраться не вышло"):
            si.resolve_for(DAY, tmp_path)


def test_unfilled_group_sheet_is_not_published_rather_than_unreachable(tmp_path, monkeypatch, google):
    """Каркас дат без пар (колледж заводит лист на каникулах) — лист
    прочитан: это «ещё не выложено», а не «добраться не вышло» со stale у всех.
    Поиск берёт ближайший известный лист."""
    sheets = visible("расписание групп 01.-05.09", "расписание групп 14.-19.09")
    setup_lookup(
        monkeypatch, google,
        sheets,
        {
            "расписание групп 01.-05.09": ("2026-09-02", "2026-09-12"),
            "расписание групп 14.-19.09": SheetTooSmall,
        },
    )
    assert si.resolve_for(DAY, tmp_path) == ("расписание групп 01.-05.09", "1")


def test_new_sheet_with_two_dates_is_found(tmp_path, monkeypatch, google, fixture_csv):
    """Новый лист, где заполнены только понедельник и вторник, — наш лист:
    поиск узнаёт его по заголовку групп, а не по объёму."""
    from whensclass.parser.csv_schedule import FIXTURE
    from whensclass.parser.export import collapse_export, read_csv

    rows = collapse_export(read_csv(fixture_csv), FIXTURE.min_groups)
    third = [i for i, r in enumerate(rows) if r and r[0].strip()[:2].isdigit()][2]
    import csv
    import io
    out = io.StringIO()
    csv.writer(out).writerows(rows[:third])
    monkeypatch.setattr(si.settings, "min_groups", FIXTURE.min_groups)
    monkeypatch.setattr(si, "list_sheets", lambda: visible("расписание групп 02.-03.09"))
    serve_csv(google, lambda gid: out.getvalue())
    title, gid = si.resolve_for(dt.date(2026, 9, 3), tmp_path)
    assert title == "расписание групп 02.-03.09" and gid == "1"


def test_empty_date_skeleton_does_not_count_as_covered(tmp_path, monkeypatch, google):
    """Колледж вписал даты на месяц вперёд без пар. Покрытие листа для поиска
    — до последнего дописанного дня, иначе новую вкладку он не прочтёт вовсе."""
    sheets = visible("расписание групп 01.-19.09")
    text = groups_csv(dt.date(2026, 9, 2), dt.date(2026, 11, 2), dt.date(2026, 9, 26))
    monkeypatch.setattr(si.settings, "min_groups", 3)
    monkeypatch.setattr(si, "list_sheets", lambda: sheets)
    serve_csv(google, lambda gid: text)
    si.resolve_for(dt.date(2026, 9, 21), tmp_path, deep=True)
    index = sheet_memory.SheetIndex(tmp_path)
    assert index.known["расписание групп 01.-19.09"]["to"] == "2026-09-26"
    assert index.covering(dt.date(2026, 9, 28)) is None


@pytest.mark.parametrize(
    ("is_today", "has_lessons", "has_full_sheet", "expected_gid"),
    [(True, True, False, "1"), (False, True, False, "2"),
     (True, False, False, "2"), (True, True, True, "2")],
)
def test_partly_filled_day_during_session(
    tmp_path, monkeypatch, google, is_today, has_lessons, has_full_sheet, expected_gid,
):
    previous_day = DAY - dt.timedelta(days=1)
    monkeypatch.setattr(si, "_today", lambda: DAY if is_today else previous_day)
    sheets = visible("расписание групп 13.-14.09", "расписание групп 15.-19.09")
    end = dt.date(2026, 9, 19)
    partial = groups_csv(dt.date(2026, 9, 12), DAY, previous_day, partial=has_lessons)
    following = groups_csv(DAY if has_full_sheet else DAY + dt.timedelta(days=1), end, end)
    monkeypatch.setattr(si.settings, "min_groups", 3)
    monkeypatch.setattr(si, "list_sheets", lambda: sheets)
    serve_csv(google, lambda gid: partial if gid == "1" else following)

    downloaded = {}
    assert si.resolve_for(DAY, tmp_path, deep=True, downloaded=downloaded)[1] == expected_gid
    if has_full_sheet or expected_gid == "1":
        assert downloaded == {expected_gid: partial if expected_gid == "1" else following}
    expected_covering = sheets[int(expected_gid) - 1].title if has_full_sheet or expected_gid == "1" else None
    covering = sheet_memory.SheetIndex(tmp_path).covering(DAY)
    assert (covering[0] if covering else None) == expected_covering


def test_best_partial_sheet_wins_once_and_only_its_range_grows(tmp_path, monkeypatch, google):
    sheets = visible("Расписание групп А", "Расписание групп Б", "Расписание групп В")
    first = DAY - dt.timedelta(days=2)
    texts = {
        sheet.gid: groups_csv(first, DAY, first, partial=count, groups=5)
        for sheet, count in zip(sheets, (1, 2, 2), strict=True)
    }
    monkeypatch.setattr(si, "_today", lambda: DAY)
    monkeypatch.setattr(si.settings, "min_groups", 5)
    monkeypatch.setattr(si, "list_sheets", lambda: sheets)
    serve_csv(google, lambda gid: texts.pop(gid))

    best = texts["2"]
    downloaded = {}
    assert si.resolve_for(DAY, tmp_path, downloaded=downloaded) == (sheets[1].title, "2")
    assert not texts
    assert downloaded == {"2": best}
    known = sheet_memory.SheetIndex(tmp_path).known
    assert [known[s.title]["to"] for s in sheets] == ["2026-09-12", "2026-09-14", "2026-09-12"]
    assert not sheet_memory._recent_miss(tmp_path, DAY)


@pytest.mark.parametrize(("other", "error", "reason"), [
    ("График", httpx.ConnectError, "не удалось загрузить"),
    ("Расписание ГРУПП В", si.SheetNotFound, "групп Б'.*ГРУПП В'.*добраться не вышло"),
])
def test_partial_sheet_does_not_hide_unreachable_groups(tmp_path, monkeypatch, google, other, error, reason):
    sheets = visible("Расписание групп А", "Расписание групп Б", other)
    first = DAY - dt.timedelta(days=2)
    sheet_memory.SheetIndex(tmp_path).remember("прежнее имя", "1", first, first)
    partial = groups_csv(first, DAY, first, partial=1)
    monkeypatch.setattr(si, "_today", lambda: DAY)
    monkeypatch.setattr(si.settings, "min_groups", 3)
    monkeypatch.setattr(si, "list_sheets", lambda: sheets)

    def fetch(gid):
        if gid == "2":
            return None
        return partial if gid == "1" else ""

    serve_csv(google, fetch)
    downloaded = {}
    with pytest.raises(error, match=reason):
        si.resolve_for(DAY, tmp_path, downloaded=downloaded)
    assert not downloaded
    index = sheet_memory.SheetIndex(tmp_path)
    assert list(index.known) == [sheets[0].title]
    assert index.covering(first) == (sheets[0].title, "1")
    assert index.covering(DAY) is None
    assert not sheet_memory._recent_miss(tmp_path, DAY)


def test_full_sheet_stops_search_after_unread_candidate(tmp_path, monkeypatch, google):
    sheets = visible("Расписание групп А", "Расписание групп Б", "Расписание групп В")
    monkeypatch.setattr(si.settings, "min_groups", 3)
    monkeypatch.setattr(si, "list_sheets", lambda: sheets)
    fetched = []
    text = groups_csv(DAY, DAY, DAY)

    def fetch(gid):
        fetched.append(gid)
        return "" if gid == "1" else text

    serve_csv(google, fetch)
    downloaded = {}
    assert si.resolve_for(DAY, tmp_path, downloaded=downloaded) == (sheets[1].title, "2")
    assert fetched == ["1", "2"]
    assert downloaded == {"2": text}


def test_closed_table_during_search_is_closed_not_unreachable(tmp_path, monkeypatch, google):
    """Закрытая таблица при поиске листа — закрытая, а не «добраться не вышло»."""
    sheets = visible("расписание групп 28.09-03.10")
    setup_lookup(monkeypatch, google, sheets, {"расписание групп 28.09-03.10": si.gsheets.SheetClosed})
    with pytest.raises(si.gsheets.SheetClosed):
        si.resolve_for(dt.date(2026, 9, 28), tmp_path, deep=True)


def test_next_sheet_is_searched_deep_when_the_refresh_is_deep(tmp_path, monkeypatch, google):
    """Поиск следующего листа — глубокий, как и заход: иначе свежий промах
    спрячет только что появившийся лист до ночи."""
    index = sheet_memory.SheetIndex(tmp_path)
    index.remember("лист A", "1", dt.date(2026, 9, 21), dt.date(2026, 9, 26))
    day = dt.date(2026, 9, 27)
    sheet_memory._remember_miss(tmp_path, day)
    tabs = visible("Расписание групп A", "Расписание групп B")
    setup_lookup(monkeypatch, google, tabs, {
        tabs[0].title: ("2026-09-21", "2026-09-26"),
        tabs[1].title: ("2026-09-28", "2026-10-03"),
    })
    window = si.resolve_window(dt.date(2026, 9, 25), 8, tmp_path, deep=True)
    assert window == [("лист A", "1"), (tabs[1].title, "2")]
    assert len(google.requests) == 2


@pytest.mark.parametrize("trouble", [ConnectionError, None])
def test_calendar_that_did_not_come_is_not_alarming_either(tmp_path, monkeypatch, google, trouble):
    """«Тревожимся только за листы групп» — и в ветках «не прочитался» и
    «пустой ответ», а не только в отказе разбора."""
    sheets = visible("Календарный график 2026-2027г.", "расписание групп 01.-05.09")
    setup_lookup(
        monkeypatch, google, sheets,
        {"Календарный график 2026-2027г.": trouble,
         "расписание групп 01.-05.09": ("2026-08-24", "2026-08-29")},
    )
    # День не покрыт никем: решает только то, до чего не добрались. График —
    # не повод; берётся ближайший лист групп, а не «добраться не вышло».
    title, _ = si.resolve_for(DAY, tmp_path)
    assert title == "расписание групп 01.-05.09"


def test_sheet_renamed_in_place_is_read_once(tmp_path, monkeypatch, google):
    """Колледж переименовал лист, gid тот же. В окне он нужен один раз."""
    title = "Расписание групп, новое имя"
    setup_lookup(monkeypatch, google, visible(title), {title: ("2026-09-21", "2026-10-03")})
    index = sheet_memory.SheetIndex(tmp_path)
    index.remember("старое имя", "1", dt.date(2026, 9, 21), dt.date(2026, 9, 26))
    assert si.resolve_window(dt.date(2026, 9, 25), 8, tmp_path, deep=True) == [(title, "1")]
    assert len(google.requests) == 1
    assert list(sheet_memory.SheetIndex(tmp_path).known) == [title]


def test_recreated_tab_with_same_title_replaces_old_gid(tmp_path, monkeypatch, google):
    title = "Расписание групп A"
    setup_lookup(monkeypatch, google, [SheetInfo(title, "2")], {title: ("2026-09-21", "2026-10-03")})
    index = sheet_memory.SheetIndex(tmp_path)
    index.remember(title, "1", dt.date(2026, 9, 21), dt.date(2026, 9, 26))
    downloaded = {}
    sheets = si.resolve_window(dt.date(2026, 9, 25), 8, tmp_path, deep=True, downloaded=downloaded)
    assert sheets == [(title, "2")]
    assert len(google.requests) == 1
    assert list(downloaded) == ["2"]


def test_network_blip_on_the_next_sheet_keeps_the_current(tmp_path, monkeypatch, google):
    title = "Расписание групп Б"
    setup_lookup(monkeypatch, google, [SheetInfo(title, "2")], {title: httpx.ConnectError})
    index = sheet_memory.SheetIndex(tmp_path)
    index.remember("лист A", "1", dt.date(2026, 9, 21), dt.date(2026, 9, 26))
    assert si.resolve_window(dt.date(2026, 9, 25), 8, tmp_path, deep=True) == [("лист A", "1")]
    assert len(google.requests) == 1


def test_sheets_api_unreachable_is_a_network_failure(monkeypatch):
    """Обрыв сети у Sheets API — сеть (полчаса льготы), а не «лист не найден»
    с тревогой сразу; и не отказ ключа."""
    def unreachable(key):
        raise httpx.ConnectError("нет маршрута")

    monkeypatch.setattr(si.settings, "sheets_api_key", "ключ")
    monkeypatch.setattr(si, "_last_list", None)
    monkeypatch.setattr(si, "_api_failures", 0)
    monkeypatch.setattr(si.gsheets, "list_sheets_via_api", unreachable)
    with pytest.raises(httpx.ConnectError):
        si.list_sheets()
    assert si._api_failures == 0


@pytest.mark.parametrize("status", [429, 503])
def test_google_busy_while_looking_for_the_next_sheet_keeps_the_current(tmp_path, monkeypatch, google, status):
    """429 или 5xx от Google при поиске следующего листа — следующий не
    главнее текущего: отдаём что есть, а не роняем заход."""
    index = sheet_memory.SheetIndex(tmp_path)
    index.remember("расписание групп 21.-03.10", "111", dt.date(2026, 9, 21), dt.date(2026, 10, 3))
    monkeypatch.setattr(si, "list_sheets", lambda: [
        SheetInfo(title="расписание групп 21.-03.10", gid="111", hidden=False),
        SheetInfo(title="расписание групп 05.10-17.10", gid="222", hidden=False),
    ])
    google.reply = httpx.Response(status)
    got = si.resolve_window(dt.date(2026, 9, 28), 12, tmp_path, deep=True)
    assert [gid for _, gid in got] == ["111"]



def test_search_memory_on_a_full_disk_does_not_fail_the_search(tmp_path, monkeypatch):
    """Диск не записал память поиска — найденный лист всё равно отдаётся."""
    import datetime as dt

    from whensclass.sources import sheet_memory

    def full(*a, **k):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(sheet_memory, "write_json", full)
    index = sheet_memory.SheetIndex(tmp_path)
    index.remember("лист", "1", dt.date(2026, 9, 2), dt.date(2026, 9, 12))
    assert index.covering(dt.date(2026, 9, 3)) == ("лист", "1")
