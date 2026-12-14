"""PNG «картинка дня» для отправки в чат.

Рендер — по готовому телу /v1/schedule на один день: те же пары, звонки и
состояние дня, что видит приложение. Пиксели собираются Pillow, шрифт —
системный, с кириллицей и полужирным начертанием; список путей можно задать
переменной WHENSCLASS_IMAGE_FONT.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import io
import json
import logging
import os
import pathlib
import tempfile
from functools import cache

from PIL import Image, ImageDraw, ImageFont

WIDTH = 1080
MARGIN = 64
RADIUS = 32

BG = (0x00, 0x00, 0x00)
CARD = (0x14, 0x14, 0x14)
MAIN = (0xF5, 0xF5, 0xF5)
QUIET = (0x9A, 0xA0, 0xA6)
ACCENT = (0xFF, 0x6B, 0x70)

WEEKDAYS = ("Понедельник", "Вторник", "Среда", "Четверг",
            "Пятница", "Суббота", "Воскресенье")
MONTHS = ("января", "февраля", "марта", "апреля", "мая", "июня", "июля",
          "августа", "сентября", "октября", "ноября", "декабря")

# Слова календарного графика — те же, что в дне приложения и на сайте.
STATES = {
    "session": "по графику сессия",
    "holidays": "каникулы",
    "practice": "практика",
}

# Версия раскладки входит в ключ кэша вместе с данными картинки.
log = logging.getLogger(__name__)

RENDER_VERSION = 6

MAX_CARDS = 7
CARD_PAD = 24
CARD_GAP = 12
TIME_LINE = 44
SUBJECT_LINE = 54
BOTTOM_LINE = 42
FOOTER = "kogda-para-nsk.ru"

# Свой шрифт — в api/fonts: на сервере шрифтов может не быть вовсе, а без
# кириллицы картинка не собирается. DejaVu Sans, урезанный до нужных знаков
# (латиница, кириллица, цифры и пунктуация), лицензия рядом, LICENSE.
BUNDLED = (
    (str(pathlib.Path(__file__).parent / "fonts" / "DejaVuSans-Bold.ttf"),
     str(pathlib.Path(__file__).parent / "fonts" / "DejaVuSans-Regular.ttf")),
)

# Пары «полужирный, обычный» по порядку. env задаёт один файл на оба
# начертания: своей копии шрифта на сервере может не быть.
FONT_PAIRS = BUNDLED + (
    ("/usr/share/fonts/google-noto/NotoSans-Bold.ttf",
     "/usr/share/fonts/google-noto/NotoSans-Regular.ttf"),
    ("/usr/share/fonts/dejavu-sans-fonts/DejaVuSans-Bold.ttf",
     "/usr/share/fonts/dejavu-sans-fonts/DejaVuSans.ttf"),
    ("/usr/share/fonts/adwaita-sans-fonts/AdwaitaSans-Bold.ttf",
     "/usr/share/fonts/adwaita-sans-fonts/AdwaitaSans-Regular.ttf"),
)

class NoFont(Exception):
    """Ни одного файла шрифта с кириллицей не нашлось."""


@cache
def _font(size: int, bold: bool = False) -> ImageFont.FreeTypeFont:
    path = os.environ.get("WHENSCLASS_IMAGE_FONT")
    if path and os.path.isfile(path):
        return ImageFont.truetype(path, size)
    for heavy, regular in FONT_PAIRS:
        for candidate in ((heavy, regular) if bold else (regular,)):
            if os.path.isfile(candidate):
                return ImageFont.truetype(candidate, size)
    raise NoFont("нет файла шрифта с кириллицей: задайте WHENSCLASS_IMAGE_FONT")


def _ellipsis(draw: ImageDraw.ImageDraw, text: str, font, width: float) -> str:
    """Обрезает строку по ширине, ставя многоточие."""
    if draw.textlength(text, font=font) <= width:
        return text
    return _cut(draw, text, font, width)


def _cut(draw: ImageDraw.ImageDraw, text: str, font, width: float) -> str:
    """Обрезает строку и ставит многоточие, даже если строка влезала."""
    while text and draw.textlength(text + "…", font=font) > width:
        text = text[:-1].rstrip()
    return text + "…"


def _fit(draw: ImageDraw.ImageDraw, text: str, font, width: float,
         max_lines: int = 2) -> list[str]:
    """Строки по словам, не шире `width`; хвост — с многоточием."""
    words = text.split()
    lines: list[str] = []
    index = 0
    while index < len(words) and len(lines) < max_lines:
        line = words[index]
        index += 1
        while index < len(words):
            trial = f"{line} {words[index]}"
            if draw.textlength(trial, font=font) <= width:
                line = trial
                index += 1
            else:
                break
        lines.append(_ellipsis(draw, line, font, width))
    if index < len(words):
        lines[-1] = _cut(draw, lines[-1].removesuffix("…"), font, width)
    return lines


def _day_span(lessons: list[dict], bells: dict) -> tuple[str, str] | None:
    """Начало первой и конец последней пары дня по звонкам; None — не по чему считать."""
    spans = [bells[str(l.get("n"))] for l in lessons
             if not l.get("x") and isinstance(l.get("n"), int) and isinstance(bells.get(str(l.get("n"))), list)
             and len(bells[str(l.get("n"))]) == 2]
    if not spans:
        return None
    return min(span[0] for span in spans), max(span[1] for span in spans)


def _date_text(day: dt.date) -> str:
    return f"{WEEKDAYS[day.weekday()]}, {day.day} {MONTHS[day.month - 1]}"


def _room_text(lesson: dict) -> str | None:
    room = lesson.get("r")
    if lesson.get("o"):
        return f"Онлайн · {room}" if room else "Онлайн"
    return f"каб. {room}" if room else None


def _time_text(lesson: dict, bells: dict) -> str:
    number = lesson.get("n")
    word = f"{number}-я пара" if isinstance(number, int) else "Пара"
    span = bells.get(str(number))
    if isinstance(span, list) and len(span) == 2:
        return f"{word} · {span[0]}–{span[1]}"
    return word


def _person(name: str) -> str:
    """«Трухачев Даниил Дмитриевич» → «Трухачев Д. Д.»: на картинке место тесно, а
    фамилии с инициалами хватает, чтобы узнать человека (как в клиентах)."""
    parts = name.split()
    if len(parts) < 2:
        return name
    return parts[0] + " " + " ".join(part[0] + "." for part in parts[1:])


def _capitalize(text: str) -> str:
    """Короткое название приходит строчным («алгоритмы», «физра») — заголовок карточки
    с маленькой буквы читался бы опечаткой."""
    return text[:1].upper() + text[1:] if text else text


def _parts(draw: ImageDraw.ImageDraw, lesson: dict, bells: dict,
           inner: int) -> dict:
    subject = _capitalize(lesson.get("sn") or lesson.get("s") or "")
    teacher = ", ".join(_person(name) for name in (lesson.get("t") or []))
    room = _room_text(lesson)
    # Длинный кабинет и длинное ФИО в одну строку не встают: тогда
    # преподаватель уходит под кабинет.
    stacked = bool(room and teacher) and (
        draw.textlength(room, font=_font(36))
        + draw.textlength(teacher, font=_font(34))
        + 24 > inner
    )
    return {
        "time": _time_text(lesson, bells),
        "lines": _fit(draw, subject, _font(44, bold=True), inner, 2),
        "room": room,
        "teacher": teacher,
        "stacked": stacked,
        "cancelled": bool(lesson.get("x")),
    }


def _height(parts: dict, pad: int, gap: int) -> int:
    height = 2 * pad + TIME_LINE + gap + len(parts["lines"]) * SUBJECT_LINE
    if parts["room"] or parts["teacher"]:
        height += gap + BOTTOM_LINE * (2 if parts["stacked"] else 1)
    return height


def _draw_card(draw: ImageDraw.ImageDraw, parts: dict, top: int, pad: int,
               gap: int) -> None:
    left = MARGIN + pad
    inner = WIDTH - 2 * MARGIN - 2 * pad
    height = _height(parts, pad, gap)
    draw.rounded_rectangle((MARGIN, top, WIDTH - MARGIN, top + height),
                           radius=RADIUS, fill=CARD)

    time_font = _font(36)
    draw.text((left, top + pad), parts["time"], font=time_font, fill=QUIET)
    if parts["cancelled"]:
        word = "отменена"
        right = WIDTH - MARGIN - pad
        draw.text((right - draw.textlength(word, font=time_font), top + pad),
                  word, font=time_font, fill=ACCENT)

    y = top + pad + TIME_LINE + gap
    subject_font = _font(44, bold=True)
    for line in parts["lines"]:
        draw.text((left, y), line, font=subject_font, fill=MAIN)
        if parts["cancelled"]:
            width = draw.textlength(line, font=subject_font)
            middle = y + SUBJECT_LINE // 2 + 4
            draw.line((left, middle, left + width, middle), fill=MAIN, width=3)
        y += SUBJECT_LINE

    if not (parts["room"] or parts["teacher"]):
        return
    y += gap
    used = 0
    if parts["room"]:
        room_font = _font(36)
        room = _ellipsis(draw, parts["room"], room_font, inner)
        draw.text((left, y), room, font=room_font, fill=ACCENT)
        used = int(draw.textlength(room, font=room_font)) + 24
    if parts["teacher"]:
        teacher_font = _font(34)
        if parts["stacked"]:
            name = _ellipsis(draw, parts["teacher"], teacher_font, inner)
            draw.text((left, y + BOTTOM_LINE), name,
                      font=teacher_font, fill=QUIET)
        else:
            name = _ellipsis(draw, parts["teacher"], teacher_font, inner - used)
            width = draw.textlength(name, font=teacher_font)
            draw.text((WIDTH - MARGIN - pad - width, y + 2), name,
                      font=teacher_font, fill=QUIET)


def render(payload: dict, day: dt.date) -> bytes:
    """PNG дня из тела /v1/schedule с `days=1`."""
    body = payload["days"][0]
    lessons = body.get("l") or []
    bells = body.get("bl") or payload.get("bells") or {}
    span = _day_span(lessons, bells) if len(lessons) > 1 else None
    notes = []
    if span is not None:
        notes.append(f"Пары с {span[0]} до {span[1]}")
    if body.get("un"):
        notes.append("День не прочитан")
    state = STATES.get(body.get("st"))
    if state and lessons:
        notes.append(state)
    inner = WIDTH - 2 * MARGIN
    measure = ImageDraw.Draw(Image.new("RGB", (1, 1)))
    cards = [_parts(measure, lesson, bells, inner - 2 * CARD_PAD) for lesson in lessons[:MAX_CARDS]]
    top = 204 + 46 * len(notes)
    content_height = sum(_height(card, CARD_PAD, CARD_GAP) for card in cards)
    content_height += CARD_GAP * max(0, len(cards) - 1)
    extra = len(lessons) - len(cards)
    footer_y = top + (content_height or 80) + (54 if extra else 0) + 32

    image = Image.new("RGB", (WIDTH, footer_y + 66), BG)
    draw = ImageDraw.Draw(image)
    name_font = _font(56, bold=True)
    draw.text((MARGIN, 48), _ellipsis(draw, payload["gn"], name_font, inner),
              font=name_font, fill=MAIN)
    draw.text((MARGIN, 122), _date_text(day), font=_font(36), fill=QUIET)
    for index, note in enumerate(notes):
        draw.text((MARGIN, 168 + index * 46), note, font=_font(32), fill=QUIET)

    if not cards:
        label = state[:1].upper() + state[1:] if state else "Пар нет"
        draw.rounded_rectangle((MARGIN, top, WIDTH - MARGIN, top + 80), radius=RADIUS, fill=CARD)
        draw.text((MARGIN + CARD_PAD, top + 16), label, font=_font(36, bold=True), fill=MAIN)
    else:
        y = top
        for card in cards:
            _draw_card(draw, card, y, CARD_PAD, CARD_GAP)
            y += _height(card, CARD_PAD, CARD_GAP) + CARD_GAP
        if extra:
            draw.text((MARGIN, y), f"и ещё {extra}", font=_font(36), fill=QUIET)

    footer_font = _font(28)
    width = draw.textlength(FOOTER, font=footer_font)
    draw.text(((WIDTH - width) / 2, footer_y), FOOTER,
              font=footer_font, fill=QUIET)

    buffer = io.BytesIO()
    image.save(buffer, "PNG")
    return buffer.getvalue()


def day_png(payload: dict, day: dt.date, directory: pathlib.Path) -> bytes:
    """PNG дня из кэша на диске или после рендера.

    Ключ учитывает данные дня, звонки и версию рисунка. При тех же
    данных отдаётся готовый файл.
    """
    key = hashlib.blake2b(
        json.dumps((RENDER_VERSION, day.isoformat(), payload["gn"], payload["days"][0],
                    payload.get("bells")), sort_keys=True).encode(),
        digest_size=16,
    ).hexdigest()
    path = directory / f"{key}.png"
    try:
        return path.read_bytes()
    except OSError:
        pass

    png = render(payload, day)
    try:
        _store(path, png)
    except OSError as exc:
        log.warning("картинка дня не записалась в кэш: %s", type(exc).__name__)
    return png


def _store(path: pathlib.Path, data: bytes) -> None:
    """Файл целиком или никак: читатель не увидит половину PNG."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as out:
            out.write(data)
            out.flush()
            os.fsync(out.fileno())
        os.replace(name, path)
    except BaseException:
        pathlib.Path(name).unlink(missing_ok=True)
        raise
