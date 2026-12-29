"""Собирает векторы для Android и сайта из assets/logo-ngok.svg.

    python tools/logo_to_vector.py
    python tools/make_launcher_icons.py
"""

from __future__ import annotations

import argparse
import math
import pathlib
import re

ROOT = pathlib.Path(__file__).resolve().parents[1]
SOURCE = ROOT / "assets" / "logo-ngok.svg"
DRAWABLE = ROOT / "android" / "app" / "src" / "main" / "res" / "drawable"
WEB = ROOT / "web" / "assets"
BRAND = "#D60403"

# Координаты рисунка в квадрате 128 × 128. У часовой стрелки учтены 20 минут.
CENTER = (64, 33)
RADIUS = 25.5
STROKE = 4.6
GAP = 7.5
EDGE_Y = round(CENTER[1] + math.sqrt(RADIUS ** 2 - GAP ** 2), 2)
HANDS = ((52.7378, 37.0991), (78.1335, 41.16))
NINE = ((52, 33), (64, 16.68))
# Ось по шпилю, чуть правее середины исходного SVG.
LOGO_SCALE, LOGO_LEFT, LOGO_TOP = 0.277, 0.1515, 52


def dial(hands: tuple) -> str:
    (x, y), (a, b) = hands
    return (f"M{CENTER[0] - GAP} {EDGE_Y}A{RADIUS} {RADIUS} 0 1 1 {CENTER[0] + GAP} {EDGE_Y} "
            f"M{x} {y}L{CENTER[0]} {CENTER[1]}L{a} {b}")


def read_source() -> tuple[list[str], float, float]:
    svg = SOURCE.read_text(encoding="utf-8")
    paths = [" ".join(d.split()) for d in re.findall(r'<path d="([^"]+)"', svg)]
    if not paths:
        raise SystemExit(f"в {SOURCE} нет ни одного контура")
    box = re.search(r'viewBox="0 0 ([\d.]+) ([\d.]+)"', svg)
    if not box:
        raise SystemExit(f"в {SOURCE} не нашёл viewBox")
    return paths, float(box.group(1)), float(box.group(2))


def contours(paths: list[str], indent: str, stroke: bool = False) -> str:
    outline = (f'{indent}    android:strokeColor="{BRAND}" android:strokeWidth="52" android:strokeLineJoin="round"\n'
               if stroke else "")
    return "\n".join(
        f'{indent}<path\n{indent}    android:fillColor="{BRAND}"\n'
        f'{outline}'
        f'{indent}    android:pathData="{d}" />'
        for d in paths
    )


def main() -> None:
    paths, width, height = read_source()

    # У исходника система координат перевёрнута по вертикали и увеличена
    # в десять раз — эта группа возвращает контуры на место.
    flip = (f'android:translateY="{height}"\n'
            f'            android:scaleX="0.1"\n'
            f'            android:scaleY="-0.1"')

    (DRAWABLE / "logo_ngok.xml").write_text(
        f"""<?xml version="1.0" encoding="utf-8"?>
<!-- Собран из assets/logo-ngok.svg скриптом tools/logo_to_vector.py. -->
<vector xmlns:android="http://schemas.android.com/apk/res/android"
    android:width="{int(width)}dp"
    android:height="{int(height)}dp"
    android:viewportWidth="{width}"
    android:viewportHeight="{height}">
    <group
        {flip}>
{contours(paths, "        ")}
    </group>
</vector>
""",
        encoding="utf-8",
    )

    inner_flip = flip.replace("\n", "\n    ")
    # Укорачиваем только нижнюю черту, чтобы она поместилась в безопасный круг 66 dp.
    for suffix, hands in (("", HANDS), ("_0900", NINE)):
        vector = f"""<?xml version="1.0" encoding="utf-8"?>
<!-- Собран скриптом tools/logo_to_vector.py. -->
<vector xmlns:android="http://schemas.android.com/apk/res/android"
    android:width="108dp"
    android:height="108dp"
    android:viewportWidth="234"
    android:viewportHeight="234">
    <group android:translateX="53" android:translateY="53">
        <group android:pivotX="64" android:pivotY="33" android:translateY="-2"
            android:scaleX="1.16" android:scaleY="1.16">
            <path
                android:strokeColor="{BRAND}"
                android:strokeWidth="5.6"
                android:strokeLineCap="round"
                android:strokeLineJoin="round"
                android:pathData="{dial(hands)}" />
        </group>
        <group
            android:translateX="{LOGO_LEFT}"
            android:translateY="{LOGO_TOP}"
            android:scaleX="{LOGO_SCALE}"
            android:scaleY="{LOGO_SCALE}">
            <group
                {inner_flip}>
{contours(paths[:-1], "                ", stroke=True)}
                <group android:pivotX="2300" android:scaleX="0.76" android:translateY="200">
{contours(paths[-1:], "                    ", stroke=True)}
                </group>
            </group>
        </group>
    </group>
</vector>
"""
        for variant, color in (("", BRAND), ("_dark", "#FF706B")):
            target = DRAWABLE / f"ic_launcher{variant}{suffix}_foreground.xml"
            target.write_text(vector.replace(BRAND, color), encoding="utf-8")

        # На строке состояния остаётся только силуэт. Стрелки совпадают с ярлыком.
        arrows = "M9.35,6.6 H12 V3.1" if hands == NINE else "M9.5,7.51 L12,6.6 L15.03,8.35"
        (DRAWABLE / f"ic_notification{suffix}.xml").write_text(
            f"""<?xml version="1.0" encoding="utf-8"?>
<!-- Собран скриптом tools/logo_to_vector.py. -->
<vector xmlns:android="http://schemas.android.com/apk/res/android"
    android:width="24dp" android:height="24dp"
    android:viewportWidth="24" android:viewportHeight="24">
    <path
        android:strokeColor="#FFFFFF" android:strokeWidth="1.9"
        android:strokeLineCap="round" android:strokeLineJoin="round"
        android:pathData="M9.8,11.53 A5.4,5.4 0 1,1 14.2,11.53 {arrows}" />
    <path
        android:strokeColor="#FFFFFF" android:strokeWidth="1.6"
        android:strokeLineCap="round" android:strokeLineJoin="round"
        android:pathData="M1,19 H4 L5.7,14.7 L7.4,18 H9.3 L12,11 L14.7,18 H16.6 L18.3,14.7 L20,19 H23 M2,22.5 H22" />
</vector>
""",
            encoding="utf-8",
        )
    (WEB / "icon.svg").write_text(web_icon(paths, height), encoding="utf-8")


def web_icon(paths: list[str], height: float, hands: tuple = HANDS) -> str:
    building = "".join(f'<path d="{d}"/>' for d in paths)
    return f"""<svg xmlns="http://www.w3.org/2000/svg" viewBox="-12 -12 152 152">
<rect x="-12" y="-12" width="152" height="152" rx="34" fill="#fff"/>
<path d="{dial(hands)}" fill="none" stroke="{BRAND}" stroke-width="{STROKE}" stroke-linecap="round" stroke-linejoin="round"/>
<g fill="{BRAND}" transform="translate({LOGO_LEFT} {LOGO_TOP}) scale({LOGO_SCALE}) translate(0 {height}) scale(.1 -.1)">{building}</g>
</svg>
"""


if __name__ == "__main__":
    # Ключей нет; --help и опечатка в ключе — справка, а не перезапись файлов.
    argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter).parse_args()
    main()
