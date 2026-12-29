"""Рисует растровые иконки приложения и сайта из того же логотипа, что и векторная.

Зачем: адаптивной иконки (mipmap-anydpi-v26) хватает лаунчеру, но не всему.
Системная плашка «скопировано», некоторые диалоги и оболочки просят обычный
растр — и, не найдя его, показывают стандартного андроида вместо нашей иконки.

Звать после tools/logo_to_vector.py или когда меняется рисунок иконки.

    python tools/make_launcher_icons.py
"""

from __future__ import annotations

import math
import re

from logo_to_vector import (
    BRAND,
    CENTER,
    DRAWABLE,
    EDGE_Y,
    GAP,
    HANDS,
    LOGO_LEFT,
    LOGO_SCALE,
    LOGO_TOP,
    RADIUS,
    STROKE,
    WEB,
    read_source,
)
from PIL import Image, ImageColor, ImageDraw

RES = DRAWABLE.parent
RED = ImageColor.getrgb(BRAND)
DENSITIES = {"mdpi": 48, "hdpi": 72, "xhdpi": 96, "xxhdpi": 144, "xxxhdpi": 192}


def bezier(p0, p1, p2, p3, steps: int = 12):
    """Точки кубической кривой — Pillow умеет только ломаные."""
    for i in range(1, steps + 1):
        t = i / steps
        u = 1 - t
        yield (
            u * u * u * p0[0] + 3 * u * u * t * p1[0] + 3 * u * t * t * p2[0] + t * t * t * p3[0],
            u * u * u * p0[1] + 3 * u * u * t * p1[1] + 3 * u * t * t * p2[1] + t * t * t * p3[1],
        )


def parse_path(data: str) -> list[list[tuple[float, float]]]:
    """Разбирает контуры логотипа: в нём только M, c, l, v, h и z."""
    tokens = re.findall(r"[MmCcLlHhVvZz]|-?\d*\.?\d+", data)
    contours: list[list[tuple[float, float]]] = []
    current: list[tuple[float, float]] = []
    x = y = 0.0
    command = ""
    i = 0

    def number() -> float:
        nonlocal i
        value = float(tokens[i])
        i += 1
        return value

    while i < len(tokens):
        token = tokens[i]
        if re.match(r"[A-Za-z]", token):
            command = token
            i += 1
            if command in "Zz":
                if current:
                    contours.append(current)
                    current = []
                continue

        if command in "Mm":
            dx, dy = number(), number()
            x, y = (x + dx, y + dy) if command == "m" else (dx, dy)
            if current:
                contours.append(current)
            current = [(x, y)]
            command = "l" if command == "m" else "L"
        elif command in "Cc":
            coords = [number() for _ in range(6)]
            if command == "c":
                p1 = (x + coords[0], y + coords[1])
                p2 = (x + coords[2], y + coords[3])
                p3 = (x + coords[4], y + coords[5])
            else:
                p1, p2, p3 = (coords[0], coords[1]), (coords[2], coords[3]), (coords[4], coords[5])
            current.extend(bezier((x, y), p1, p2, p3))
            x, y = p3
        elif command in "Ll":
            dx, dy = number(), number()
            x, y = (x + dx, y + dy) if command == "l" else (dx, dy)
            current.append((x, y))
        elif command in "Hh":
            dx = number()
            x = x + dx if command == "h" else dx
            current.append((x, y))
        elif command in "Vv":
            dy = number()
            y = y + dy if command == "v" else dy
            current.append((x, y))
        else:
            i += 1

    if current:
        contours.append(current)
    return contours


def draw_icon(canvas: int) -> Image.Image:
    # Рисуем с запасом разрешения, чтобы на маленьких значках не терялись тонкие линии.
    scale = 16
    size = scale * canvas
    shift = (canvas - 128) * scale / 2

    def point(x: float, y: float):
        return round(x * scale + shift), round(y * scale + shift)

    image = Image.new("RGB", (size, size), "white")
    draw = ImageDraw.Draw(image)
    x, y = CENTER
    r = RADIUS + STROKE / 2
    arc = math.degrees(math.asin(GAP / RADIUS))
    draw.arc([point(x - r, y - r), point(x + r, y + r)], 90 + arc, 450 - arc, fill=RED, width=round(STROKE * scale))
    draw.line([point(*HANDS[0]), point(x, y), point(*HANDS[1])], fill=RED, width=round(STROKE * scale))
    for cx, cy in [*HANDS, CENTER, (x - GAP, EDGE_Y), (x + GAP, EDGE_Y)]:
        r = STROKE / 2
        draw.ellipse([point(cx - r, cy - r), point(cx + r, cy + r)], fill=RED)

    paths, _, height = read_source()
    for data in paths:
        for contour in parse_path(data):
            draw.polygon([point(LOGO_LEFT + u * .1 * LOGO_SCALE, LOGO_TOP + (height - v * .1) * LOGO_SCALE)
                          for u, v in contour], fill=RED)
    return image


def main() -> None:
    icon = draw_icon(152)
    icon.resize((180, 180), Image.Resampling.LANCZOS).save(WEB / "apple-touch-icon.png", optimize=True)
    # Для круглой маски оставляем поля. Приложение на Android обрезается системой отдельно.
    safe = draw_icon(204)
    safe.resize((512, 512), Image.Resampling.LANCZOS).save(WEB / "icon-512.png", optimize=True)
    rounded = icon.convert("RGBA")
    mask = Image.new("L", icon.size)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, icon.width - 1, icon.height - 1), radius=icon.width * 34 / 152, fill=255)
    rounded.putalpha(mask)
    rounded.resize((192, 192), Image.Resampling.LANCZOS).save(WEB / "icon-192.png", optimize=True)

    circle = draw_icon(174).convert("RGBA")
    mask = Image.new("L", circle.size)
    ImageDraw.Draw(mask).ellipse((0, 0, circle.width - 1, circle.height - 1), fill=255)
    circle.putalpha(mask)
    for density, size in DENSITIES.items():
        folder = RES / f"mipmap-{density}"
        folder.mkdir(parents=True, exist_ok=True)
        for name, image in (("ic_launcher", rounded), ("ic_launcher_round", circle)):
            image.resize((size, size), Image.Resampling.LANCZOS).save(folder / f"{name}.png", optimize=True)


if __name__ == "__main__":
    main()
