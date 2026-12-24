"""Рисунки курса: python -m spinalatlas.build.course_images [папка со снимками экрана]

Схемы строятся из встроенного атласа (Вещицкий и др., 2022, CC BY 4.0) и синтетических срезов,
снимки экрана делает tests/web с переменной SPINALATLAS_SHOTS.
"""
from __future__ import annotations

import base64
import re
import sys
import tempfile
from html import escape
from pathlib import Path

import cv2
import numpy as np
from shapely.affinity import rotate, scale, translate

from ..core import atlas, io, pipeline, regions, report, synthetic
from ..core.paths import RESOURCES, init_workspace, use_workspace

OUT = Path(__file__).resolve().parents[1] / "courses" / "illustrations"
INK, SOFT, LINE = "#16262c", "#51666e", "#9fb3ba"
FONT = "font-family='Segoe UI, Noto Sans, sans-serif'"


def d(poly, k, x, y) -> str:
    """Контур в мм -> путь SVG; (x, y) — место центра канала."""
    out = []
    for g in getattr(poly, "geoms", [poly]):
        out += ["M" + "L".join(f"{x + k * a:.1f},{y - k * b:.1f}" for a, b in ring.simplify(0.4 / k).coords) + "Z" for ring in (g.exterior, *g.interiors)]
    return "".join(out)


def text(x, y, s, size=15, color=INK, anchor="start", weight=400) -> str:
    return f"<text x='{x:.0f}' y='{y:.0f}' {FONT} font-size='{size}' font-weight='{weight}' fill='{color}' text-anchor='{anchor}'>{escape(s)}</text>"


def svg(name: str, w: int, h: int, body: str, title: str) -> None:
    (OUT / name).write_text(f"<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 {w} {h}' role='img'><title>{escape(title)}</title><rect width='{w}' height='{h}' fill='#fff'/>{body}</svg>", encoding="utf-8")


def laminae(pid: str, k: float, x: float, y: float, side: int = 1, names: bool = True) -> str:
    out = ""
    for r in sorted(regions.load(pid), key=lambda r: -r["polygon"].area):
        p = scale(r["polygon"], side, 1, origin=(0, 0))
        out += f"<path d='{d(p, k, x, y)}' fill='{report.COLORS[r['name']]}' stroke='{INK}' stroke-width='1'/>"
    if names:
        for r in regions.load(pid):
            if r["polygon"].area * k * k > 260 and r["name"] != "?":
                c = scale(r["polygon"], side, 1, origin=(0, 0)).representative_point()
                out += f"<text x='{x + k * c.x:.0f}' y='{y - k * c.y + 5:.0f}' {FONT} font-size='14' font-weight='600' text-anchor='middle' fill='{INK}' stroke='#fff' stroke-width='3' paint-order='stroke'>{r['name']}</text>"
    return out


def both(p):
    return p.union(scale(p, -1, 1, origin=(0, 0)))


def main() -> None:
    io.utf8_console()
    OUT.mkdir(parents=True, exist_ok=True)
    at = atlas.load()

    parts = [("шейный", "C", 8, "#c9dff0"), ("грудной", "T", 13, "#d5ead9"), ("поясничный", "L", 7, "#f6e3bd"), ("крестцовый", "S", 3, "#eccfd9"), ("хвостовой", "Co", 2, "#ddd6ee")]
    body, x = "", 30.0
    for title, letter, n, color in parts:
        w = n * 25.5
        body += "".join(f"<rect x='{x + i * 25.5:.1f}' y='44' width='24' height='34' fill='{color}' stroke='{LINE}'/>" + text(x + i * 25.5 + 12, 66, f"{letter}{i + 1}", 11 if letter != "Co" else 10, anchor="middle") for i in range(n))
        body += text(x + w / 2, 34, title if n > 2 else "хв.", 14, SOFT, "middle")
        x += w + 4
    for i, (pid, name) in enumerate((("C6_M", "C6, шейное утолщение"), ("T8_R", "T8, грудной отдел"), ("L5_M", "L5, поясничное утолщение"), ("S2_M", "S2, крестцовый отдел"))):
        cx, cy, k = 125 + 218 * i, 225, 27
        body += f"<path d='{d(both(at[pid]['cord']), k, cx, cy)}' fill='#e4ecee' stroke='{SOFT}'/><path d='{d(both(at[pid]['gray_matter']), k, cx, cy)}' fill='#8fb3bf' stroke='{INK}' stroke-width='1'/>" + text(cx, 352, name, 14, anchor="middle")
    body += f"<path d='M30 375h{17 * 5}' stroke='{INK}' stroke-width='3'/>" + text(125, 380, "5 мм, масштаб у всех срезов один", 13, SOFT)
    svg("segments.svg", 900, 395, body, "33 сегмента и форма срезов на четырёх уровнях")

    svg("laminae.svg", 470, 460, laminae("L5_M", 118, 370, 235, -1) + text(20, 30, "L5, левая половина", 16, weight=600) + text(20, 52, "дорсальная сторона сверху", 13, SOFT) + text(390, 240, "канал", 13, SOFT), "Пластины Рекседа на уровне L5")
    svg("nuclei.svg", 700, 460, laminae("T8_R", 150, 240, 240, -1) + laminae("L4_M", 125, 610, 240, -1) + text(20, 30, "T8", 17, weight=600) + text(330, 30, "L4", 17, weight=600)
        + text(20, 445, "CN — ядро Кларка, IML — промежуточно-латеральное ядро, IMM — промежуточно-медиальное ядро", 13, SOFT), "Ядра Кларка и промежуточно-латеральное ядро на уровнях T8 и L4")

    page = cv2.imdecode(np.fromfile(RESOURCES / "atlas" / "plates" / "L5_M.jpg", np.uint8), 1)
    io.imwrite(OUT / "atlas_plate.jpg", cv2.resize(page[130:1030, 60:790], None, fx=0.85, fy=0.85, interpolation=cv2.INTER_AREA))
    io.imwrite(OUT / "neun_panel.jpg", cv2.resize(page[1075:1895, 60:760], None, fx=0.85, fy=0.85, interpolation=cv2.INTER_AREA))
    pair = [synthetic.section("L4_M", s, 3)[0] for s in ("myelin", "neun")]
    io.imwrite(OUT / "stains.jpg", cv2.resize(np.hstack(pair), (1400, round(1400 * pair[0].shape[0] / (2 * pair[0].shape[1]))), interpolation=cv2.INTER_AREA))

    big, truth = synthetic.section("L5_M", "neun", 11, 1.0)
    big, big_truth = big, truth
    cell = max(big_truth["neurons"], key=lambda q: q["r_um"])
    a, b, r = int(cell["x"]), int(cell["y"]), 70
    tiles = []
    for um in (1, 4, 12):
        t = big[b - r:b + r, a - r:a + r]
        t = cv2.resize(cv2.resize(t, None, fx=1 / um, fy=1 / um, interpolation=cv2.INTER_AREA), (420, 420), interpolation=cv2.INTER_NEAREST)
        tiles.append(cv2.copyMakeBorder(t, 0, 0, 8, 8, cv2.BORDER_CONSTANT, value=(255, 255, 255)))
    io.imwrite(OUT / "scale.png", np.hstack(tiles))

    gm, body = both(at["L4_M"]["gray_matter"]), ""
    for i, (move, turn, grow) in enumerate(((0.05, 1, 1.01), (0.28, 6, 1.05))):
        other = scale(rotate(translate(gm, move, move * 0.6), turn, origin=(0, 0)), grow, grow, origin=(0, 0))
        dice = 2 * gm.intersection(other).area / (gm.area + other.area)
        cx, cy, k = 210 + 420 * i, 170, 68
        body += f"<path d='{d(gm, k, cx, cy)}' fill='#4c9be855' stroke='#1b5fa8' stroke-width='2'/><path d='{d(other, k, cx, cy)}' fill='#e8a13a55' stroke='#a35c00' stroke-width='2'/>" + text(cx, 335, f"Dice {dice:.2f}".replace(".", ","), 18, anchor="middle", weight=600)
    svg("dice.svg", 840, 350, body, "Два контура при разном совпадении")

    with tempfile.TemporaryDirectory() as t:
        with use_workspace(init_workspace(t)):
            io.imwrite("images/s.png", synthetic.section("L4_M", "myelin", 3)[0])
            r = pipeline.run_config({"id": "Учебный срез", "image": "images/s.png", "stain": "myelin", "um_per_px": 4.0, "level": {"fraction_log_sd": 0.25, "min_mass": 0.5}, "candidates": 3, "min_agreement": 0.7}, Path(t) / "out")
        html = (Path(t) / "out" / "report.html").read_text(encoding="utf-8")
        m = re.search(r'alt="Карта пластин"[^>]*src="data:image/jpeg;base64,([^"]+)"', html)
        img = cv2.imdecode(np.frombuffer(base64.b64decode(m[1]), np.uint8), 1)
        io.imwrite(OUT / "map.jpg", cv2.resize(img, None, fx=min(1, 1100 / img.shape[1]), fy=min(1, 1100 / img.shape[1]), interpolation=cv2.INTER_AREA))
    seg = sorted(r["result"]["level"]["segments"].items(), key=lambda q: -q[1])[:7]
    print("уровень учебного среза:", seg[:4])
    body = "".join(text(70, 50 + 38 * i, n, 16, anchor="end", weight=600) + f"<rect x='84' y='{34 + 38 * i}' width='{max(2, 560 * v):.0f}' height='22' rx='4' fill='{'#0b5d74' if n == 'L4' else '#9dbfca'}'/>" + text(94 + 560 * v, 51 + 38 * i, f"{100 * v:.0f} %", 14, SOFT) for i, (n, v) in enumerate(seg))
    svg("level.svg", 760, 40 + 38 * len(seg), body, "Вероятности сегментов для учебного среза; верный ответ L4")

    def box(x, y, w, title, sub, color):
        return f"<rect x='{x}' y='{y}' width='{w}' height='74' rx='12' fill='{color}' stroke='{LINE}'/>" + text(x + w / 2, y + 32, title, 16, anchor="middle", weight=600) + text(x + w / 2, y + 54, sub, 12.5, SOFT, "middle")
    arrow = lambda x1, y1, x2, y2: f"<path d='M{x1} {y1}L{x2} {y2}' stroke='{INK}' stroke-width='1.8' marker-end='url(#a)'/>"
    body = f"<defs><marker id='a' viewBox='0 0 10 10' refX='9' refY='5' markerWidth='7' markerHeight='7' orient='auto'><path d='M0 0L10 5L0 10z' fill='{INK}'/></marker></defs>"
    body += box(20, 30, 170, "Браузер", "страницы и курс", "#f4f7f8") + box(20, 146, 170, "Консоль", "spinalatlas …", "#f4f7f8") + box(260, 88, 190, "Управление", "срезы, права, отчёты", "#dcedf2") + box(520, 88, 190, "Оркестратор", "очередь заданий", "#f6e3bd")
    body += box(780, 20, 190, "Вычислитель", "эта машина", "#d5ead9") + box(780, 156, 190, "Вычислитель", "другая, с видеокартой", "#d5ead9")
    body += arrow(190, 67, 258, 112) + arrow(190, 183, 258, 138) + arrow(450, 125, 518, 125) + arrow(778, 57, 712, 108) + arrow(778, 193, 712, 142)
    body += text(500, 262, "Вычислитель сам приходит за заданием, поэтому перезапуск любой части не прерывает расчёт", 13.5, SOFT, "middle")
    svg("architecture.svg", 990, 280, body, "Части системы")

    if len(sys.argv) > 1:
        for p in Path(sys.argv[1]).glob("*.png"):
            img = io.imread(p.resolve())
            io.imwrite(OUT / f"ui_{p.stem}.jpg", cv2.resize(img, None, fx=1100 / img.shape[1], fy=1100 / img.shape[1], interpolation=cv2.INTER_AREA))
    for p in sorted(OUT.iterdir()):
        print(p.name, p.stat().st_size)


if __name__ == "__main__":
    main()
