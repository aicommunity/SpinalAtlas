"""Рисунок для статьи: снимок с картой, масштабная линейка, легенда и источник. SVG с редактируемыми линиями и подписями.

PNG из него делает браузер: он рисует те же шрифты, что и на экране, и отдельная библиотека не нужна.
"""
from __future__ import annotations

import base64
from html import escape

import cv2
import numpy as np

INCH_MM = 25.4
BARS_UM = (50, 100, 200, 250, 500, 1000, 2000, 5000)
FONT = "Arial, 'Liberation Sans', 'DejaVu Sans', sans-serif"
WORDS = {
    "ru": {"um": "мкм", "mm": "мм", "gray": "край серого вещества", "hand": "граница проведена вручную", "doubt": "метка неуверенная", "level": "Сегмент", "refused": "Сегмент не определён",
           "source": "Границы пластин перенесены из атласа {atlas} программой SpinalAtlas {v}"},
    "en": {"um": "µm", "mm": "mm", "gray": "gray matter outline", "hand": "border drawn by hand", "doubt": "uncertain label", "level": "Level", "refused": "Level undetermined",
           "source": "Laminar borders transferred from the atlas {atlas} with SpinalAtlas {v}"},
}
DEFAULT_ATLAS = "Veshchitskii et al., 2022 (doi:10.3389/fnana.2022.1034395, CC BY 4.0)"


def bar(um_per_px: float, width_px: float) -> tuple[int, float]:
    """Круглая длина линейки около пятой части ширины: микрометры и пиксели."""
    um = min(BARS_UM, key=lambda v: abs(np.log(v / (0.2 * width_px * um_per_px))))
    return um, um / um_per_px


def _path(rings: list) -> str:
    return "".join("M" + "L".join(f"{x:.1f},{y:.1f}" for x, y in r) + "Z" for r in rings)


def build(m: dict, img: np.ndarray | None, version: str, level: str = "", width_mm: float = 170, lang: str = "ru", crop: str = "gray", photo: bool = True, fill: bool = True, names: bool = True,
          cells: bool = True, legend: bool = True, scale: bool = True) -> str:
    """m — карта результата (server.view.read), img — снимок в том же повороте (не нужен при photo=False), level — окончательный сегмент человека."""
    w, regs, color = WORDS[lang], m["regions"][m["candidates"][0]["id"]], {n["name"]: n for n in m["names"]}
    ring = np.vstack([np.array(r) for r in (m["cord"] if crop == "cord" and m["cord"] else m["gray"])])
    pad = 0.04 * np.ptp(ring[:, 0])
    bounds_wh = [img.shape[1], img.shape[0]] if img is not None else [int(m["width"]), int(m["height"])]
    x0, y0 = np.maximum(ring.min(0) - pad, 0).astype(int)
    x1, y1 = np.minimum(ring.max(0) + pad, bounds_wh).astype(int)
    pw, ph = int(x1 - x0), int(y1 - y0)
    u = pw / width_mm  # пикселей снимка в миллиметре рисунка
    size = 2.5 * u  # высота букв, 7 пунктов
    out = []
    if photo and img is not None:
        need = (pw / u) / INCH_MM * 300
        part = img[y0:y1, x0:x1]
        if need < pw:
            part = cv2.resize(part, None, fx=need / pw, fy=need / pw, interpolation=cv2.INTER_AREA)
        ok, b = cv2.imencode(".jpg", part, [cv2.IMWRITE_JPEG_QUALITY, 92])
        out.append(f'<image x="{x0}" y="{y0}" width="{pw}" height="{ph}" preserveAspectRatio="none" href="data:image/jpeg;base64,{base64.b64encode(b).decode()}"/>')
    out.append(f'<g id="regions" stroke="#1c2b30" stroke-width="{0.15 * u:.2f}" fill-rule="evenodd">')
    for r in regs:
        out.append(f'<path d="{_path(r["rings"])}" fill="{color[r["name"]]["color"] if fill else "none"}" fill-opacity="0.45"><title>{escape(r["name"])}</title></path>')
    out.append("</g>")
    if m["hand"]:
        out.append(f'<g id="hand" fill="none" stroke="#c2185b" stroke-width="{0.35 * u:.2f}">' + "".join(f'<path d="M{"L".join(f"{x:.1f},{y:.1f}" for x, y in q)}"/>' for q in m["hand"]) + "</g>")
    out.append(f'<path id="gray" d="{_path(m["gray"])}" fill="none" stroke="#00864b" stroke-width="{0.3 * u:.2f}"/>')
    unsure = False
    if cells and m["neurons"]:
        out.append(f'<g id="neurons" stroke-width="{0.12 * u:.2f}">')
        for q in m["neurons"]:
            c = color.get(q["region"], {"color": "#000000"})["color"]
            unsure |= not q["sure"]
            out.append(f'<circle cx="{q["at"][0]}" cy="{q["at"][1]}" r="{0.45 * u:.2f}" fill="{c if q["sure"] else "none"}" stroke="{"#222222" if q["sure"] else c}"/>')
        out.append("</g>")
    text = f'font-family="{escape(FONT)}" font-size="{size:.1f}" fill="#111111"'
    halo = f'stroke="#ffffff" stroke-width="{0.5 * u:.2f}" stroke-linejoin="round" paint-order="stroke"'
    if names:
        out.append(f'<g id="names" {text} {halo} text-anchor="middle" dominant-baseline="central" font-weight="bold">' + "".join(f'<text x="{r["at"][0]}" y="{r["at"][1]}">{escape(r["name"])}</text>' for r in regs) + "</g>")
    y = y1 + 0.6 * size  # под снимком: линейка, легенда, источник
    if scale and m["um_per_px"]:
        um, px = bar(m["um_per_px"], pw)
        words = f"{um // 1000} {w['mm']}" if um >= 1000 else f"{um} {w['um']}"
        y += 0.9 * size
        out.append(f'<g id="scale"><rect x="{x0}" y="{y - 0.65 * size:.1f}" width="{px:.1f}" height="{0.8 * u:.1f}" fill="#111111"/><text x="{x0 + px + 0.6 * size:.1f}" y="{y:.1f}" {text}>{words}</text></g>')
        y += 0.7 * size
    if legend:
        said = level or m["level"]["best_segment"]
        items = [("", w["refused"] if m["level"]["refused"] and not level else f"{w['level']} {said}")]
        for n in m["names"]:
            if any(r["name"] == n["name"] for r in regs):
                items.append((f'<rect y="{-0.8 * size:.1f}" width="{size:.1f}" height="{size:.1f}" fill="{n["color"]}" fill-opacity="{0.6 if fill else 1}" stroke="#555555" stroke-width="{0.1 * u:.2f}"/>',
                              n["name"] + (f" — {n['title']}" if n["title"] and lang == "ru" else "")))
        line = lambda c: f'<path d="M0,{-0.3 * size:.1f}h{size:.1f}" stroke="{c}" stroke-width="{0.4 * u:.2f}"/>'
        items += [(line("#00864b"), w["gray"])] + ([(line("#c2185b"), w["hand"])] if m["hand"] else [])
        if unsure:
            items.append((f'<circle cx="{size / 2:.1f}" cy="{-0.3 * size:.1f}" r="{0.45 * u:.2f}" fill="none" stroke="#333333" stroke-width="{0.12 * u:.2f}"/>', w["doubt"]))
        rows, x, y, bold = [], 0.0, y + size, ' font-weight="bold"'
        for mark, words in items:
            wide = (1.5 * size if mark else 0) + 0.6 * size * len(words)
            if x and x + wide > pw:
                x, y = 0.0, y + 1.5 * size
            rows.append(f'<g transform="translate({x0 + x:.1f},{y:.1f})">{mark}<text x="{1.5 * size if mark else 0:.1f}"{"" if mark else bold}>{escape(words)}</text></g>')
            x += wide + 1.2 * size
        out.append(f'<g id="legend" {text}>{"".join(rows)}</g>')
        y += 0.6 * size
    atlas_label = (m.get("atlas") or {}).get("source") or DEFAULT_ATLAS
    small, line, lines = 0.75 * size, "", []
    for word in w["source"].format(atlas=atlas_label, v=version).split():  # перенос строк вручную: в SVG его нет
        if (len(line) + len(word)) * small * 0.54 > pw and line:
            lines.append(line)
            line = ""
        line = f"{line} {word}".strip()
    lines.append(line)
    out.append(f'<g id="source" font-family="{escape(FONT)}" font-size="{small:.1f}" fill="#444444">' + "".join(f'<text x="{x0}" y="{y + (i + 1) * 1.35 * small:.1f}">{escape(t)}</text>' for i, t in enumerate(lines)) + "</g>")
    height = y + (len(lines) + 0.6) * 1.35 * small - y0
    return (f'<svg xmlns="http://www.w3.org/2000/svg" width="{width_mm:g}mm" height="{height / u:.2f}mm" viewBox="{x0} {y0} {pw} {height:.1f}">'
            f'<rect x="{x0}" y="{y0}" width="{pw}" height="{height:.1f}" fill="#ffffff"/>{"".join(out)}</svg>')
