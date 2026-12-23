"""Цифровой атлас A0: контуры среза и серого вещества из растровых схем Veshchitskii et al., 2022 (CC BY 4.0).

Система координат: мм, начало в центре канала, x — расстояние от срединной линии (латерально), y — дорсально.
На схемах изображена одна половина среза.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np
import pymupdf
from shapely.geometry import Polygon, box, mapping, shape

from .io import resolve

SEGMENTS = [f"C{i}" for i in range(1, 9)] + [f"T{i}" for i in range(1, 14)] + [f"L{i}" for i in range(1, 8)] \
    + [f"S{i}" for i in range(1, 4)] + ["Co1", "Co2"]
PARTS = {"Rostral": "R", "Middle": "M", "Caudal": "C"}
SOURCE = "Veshchitskii et al., 2022, doi:10.3389/fnana.2022.1034395, CC BY 4.0"
# Область схемы на странице 1494x1931
X0, X1, Y0, Y1 = 60, 760, 130, 1015
GRID_MM = 0.5
# Маска заливки не доходит до середины линии контура: 1 px сглаживания и половина линии толщиной 3 px
STROKE_PX = 2


@dataclass
class Plate:
    segment: str
    part: str
    page: int
    file: str
    image: np.ndarray  # вся страница, оттенки серого

    @property
    def id(self) -> str:
        return f"{self.segment}_{self.part}"


def plates(pdf_dir: str | Path):
    for f in sorted(resolve(pdf_dir).glob("Data_Sheet_*.pdf")):
        doc = pymupdf.open(f)
        for n, page in enumerate(doc):
            m = re.search(r"(Rostral|Middle|Caudal) part of (\w+) segment", " ".join(page.get_text().split()))
            if not m:
                continue
            xref = max(page.get_images(full=True), key=lambda x: x[2] * x[3])[0]
            img = cv2.imdecode(np.frombuffer(doc.extract_image(xref)["image"], np.uint8), 0)
            yield Plate(m[2], PARTS[m[1]], n, f.name, img)


def _disk(r: int) -> np.ndarray:
    return cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * r + 1, 2 * r + 1))


def _fill_largest(mask: np.ndarray) -> np.ndarray:
    cs, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)
    out = np.zeros_like(mask)
    cv2.drawContours(out, [max(cs, key=cv2.contourArea)], -1, 1, -1)
    return out


def _dark_rows(strip: np.ndarray) -> np.ndarray:
    """Середины тёмных горизонтальных линий, пересекающих всю полосу."""
    rows, group = [], []
    for y in [*np.where((strip < 170).mean(1) > 0.8)[0], 10 ** 6]:
        if group and y - group[-1] > 2:
            rows.append(np.mean(group))
            group = []
        group.append(y)
    return np.array(rows)


def grid_rows(a: np.ndarray, mid: int) -> tuple[np.ndarray, float, int]:
    """Строки сетки 0,5 мм, их шаг в пикселях и число разных линий, на которых он держится.

    Берутся засечки шкалы справа от срединной линии и концы линий сетки у левого края: обычно срез их не закрывает.
    Засечка «0» бывает перекрыта каналом, а край канала сам похож на засечку, поэтому шаг подбирается по
    большинству, выбросы отбрасываются.
    """
    first = int(np.where((a < 110).any(0))[0][0])
    rows = np.unique(np.r_[_dark_rows(a[:, mid + 8:mid + 20]), _dark_rows(a[:, first + 2:first + 14])])
    best = None
    for y0 in rows:
        for y1 in rows[(rows > y0 + 60) & (rows < y0 + 220)]:
            k = np.round((rows - y0) / (y1 - y0))
            ok = np.abs(rows - y0 - k * (y1 - y0)) < 2.5
            if best is None or (ok.sum(), y1 - y0) > (best[0].sum(), best[1]):
                best = (ok, y1 - y0, k)
    if best is None or best[0].sum() < 3:
        raise ValueError(f"шкала не распознана, строк: {len(rows)}")
    ok, _, k = best
    step, origin = np.polyfit(k[ok], rows[ok], 1)
    full = origin + step * np.arange(-len(a) // step - 1, len(a) // step + 2)
    return full[(full > 0) & (full < len(a))], float(step), len(set(k[ok]))


def _cord(a: np.ndarray, gm: np.ndarray, mid: int) -> np.ndarray | None:
    h, w = a.shape
    near = cv2.dilate(gm, _disk(6))
    for t, k in ((120, 1), (150, 1), (170, 1), (120, 3), (150, 3), (170, 3), (185, 3), (150, 5), (170, 5), (185, 5), (200, 5)):
        free = 1 - cv2.dilate((a < t).astype(np.uint8), np.ones((k, k), np.uint8))
        free[:, mid + 2:mid + 4] = 0  # у срединной линии контур среза местами разомкнут
        n, lab, st, _ = cv2.connectedComponentsWithStats(free, connectivity=4)
        inner = [i for i in range(1, n) if st[i, 4] > 30000 and st[i, 0] > 0 and st[i, 1] > 0
                 and st[i, 0] + st[i, 2] < w and st[i, 1] + st[i, 3] < h and near[lab == i].sum() > 200]
        if not inner:
            continue
        m = _fill_largest(cv2.morphologyEx((np.isin(lab, inner) | (gm > 0)).astype(np.uint8), cv2.MORPH_CLOSE, _disk(5)))
        if 0.08 < gm.sum() / m.sum() < 0.75:
            return cv2.dilate(m, _disk((k - 1) // 2 + 1))
    return None


def _to_outline(a: np.ndarray, gm: np.ndarray, mid: int) -> np.ndarray | None:
    """Серое вещество до линии контура. Заливка кончается и у тонкого пунктира, подходящего к краю."""
    # Контур — одна большая связная линия, штрихи пунктира и буквы — мелкие отдельные пятна
    n, lab, st, _ = cv2.connectedComponentsWithStats((a < 160).astype(np.uint8))
    free = 1 - np.isin(lab, [i for i in range(1, n) if max(st[i, 2], st[i, 3]) > 120]).astype(np.uint8)
    axis = cv2.morphologyEx(gm, cv2.MORPH_CLOSE, np.ones((15, 1), np.uint8))  # без разрывов на пунктире
    free[:, mid - 8:] &= axis[:, mid - 8:]  # у срединной линии между контуром и осью остаётся щель
    n, lab, _, _ = cv2.connectedComponentsWithStats(free, connectivity=4)
    core = cv2.erode(gm, _disk(3))
    hit = np.bincount(lab[core > 0], minlength=n)
    hit[0] = 0
    full = _fill_largest(((lab == hit.argmax()) | (gm > 0)).astype(np.uint8))
    full = _fill_largest(cv2.morphologyEx(full, cv2.MORPH_OPEN, _disk(2)))
    # Буква или штрих, касаясь контура, отрезает карман у края. Белое вещество на схеме белое, поэтому
    # недостающее — это всё небелое рядом, кроме самой линии контура (4 px)
    white = cv2.morphologyEx((a >= 242).astype(np.uint8), cv2.MORPH_OPEN, _disk(1))
    n, lab, st, _ = cv2.connectedComponentsWithStats(white)
    blob = 1 - np.isin(lab, [i for i in range(1, n) if st[i, 4] > 60]).astype(np.uint8)
    blob = (blob & cv2.dilate(full, _disk(80)))[:, :mid + 1]
    blob = cv2.copyMakeBorder(blob, 0, 0, 0, 20, cv2.BORDER_REFLECT_101)  # край у срединной линии не съедать
    blob = cv2.morphologyEx(cv2.erode(blob, _disk(4)), cv2.MORPH_OPEN, _disk(1))[:, :mid + 1]
    # Мелкие добавки — наросты на стыках контура с линиями сетки, карманы крупнее
    n, lab, st, _ = cv2.connectedComponentsWithStats(blob & (1 - full[:, :mid + 1]))
    add = np.isin(lab, [i for i in range(1, n) if min(st[i, 2], st[i, 3]) >= 7 and st[i, 4] >= 60]).astype(np.uint8)
    if add.any():
        full[:, :mid + 1] |= add
        full = _fill_largest(cv2.morphologyEx(full, cv2.MORPH_CLOSE, _disk(1)))
    return full if full.sum() < 1.25 * gm.sum() else None


def extract(p: Plate) -> dict:
    """Маски половины среза в пикселях схемы, канал и масштаб. Проблемы перечислены в flags."""
    a = p.image[Y0:Y1, X0:X1]
    flags = []
    g = ((a >= 212) & (a <= 238)).astype(np.uint8)
    g = cv2.morphologyEx(cv2.morphologyEx(g, cv2.MORPH_OPEN, _disk(2)), cv2.MORPH_CLOSE, _disk(7))
    gm = _fill_largest(g)
    mid = int(np.where(gm.any(0))[0].max()) + STROKE_PX
    full = _to_outline(a, gm, mid)
    if full is None:
        flags.append("outline_open")  # контур разомкнут, осталась граница заливки
    else:
        gm = full
    cord = _cord(a, gm, mid)
    if cord is None:
        flags.append("cord_not_found")
    # Островки: тонкое и клиновидное ядра, латеральное шейное ядро. Входят в напечатанную площадь
    n, lab, st, _ = cv2.connectedComponentsWithStats(g & (1 - gm) & (gm * 0 + 1 if cord is None else cord))
    islands = np.isin(lab, [i for i in range(1, n) if st[i, 4] > 150]).astype(np.uint8)
    gm, islands = (cv2.dilate(m, _disk(STROKE_PX)) for m in (gm, islands))

    rows, step, ticks = grid_rows(a, mid)
    if ticks < 5:
        flags.append(f"grid_only_{ticks}_lines")
    # Канал лежит на нулевой строке сетки, у медиального края серого вещества
    medial = np.where(gm[:, max(0, mid - 25):mid + 1].any(1))[0]
    lo, hi = (medial.min() - 10, medial.max() + 10) if len(medial) else (0, len(a))
    n, _, st, c = cv2.connectedComponentsWithStats((a >= 120).astype(np.uint8), connectivity=4)
    cand = [i for i in range(1, n) if 60 < st[i, 4] < 1500 and abs(c[i][0] - mid) < 14
            and st[i, 0] < mid + 3 < st[i, 0] + st[i, 2] + 6 and lo < c[i][1] < hi]
    if cand:
        y = c[max(cand, key=lambda i: st[i, 4])][1]
        zero = float(rows[np.argmin(np.abs(rows - y))])
        if abs(zero - y) > 6:
            flags.append(f"canal_off_grid_{y - zero:+.0f}px")
    else:
        zero = float(rows[np.argmin(np.abs(rows - (lo + hi) / 2))])
        flags.append("canal_from_grid_only")
    return {"gm": gm, "islands": islands, "cord": cord, "mid": mid, "zero": zero, "mm_per_px": GRID_MM / step, "flags": flags}


def to_polygons(mask: np.ndarray, mid: float, zero: float, k: float) -> list[Polygon]:
    cs, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)
    return [_to_polygon(c[:, 0].astype(float), mid, zero, k) for c in sorted(cs, key=cv2.contourArea, reverse=True) if len(c) > 3]


def _to_polygon(c: np.ndarray, mid: float, zero: float, k: float) -> Polygon:
    # findContours идёт по центрам крайних пикселей, поэтому граница сдвигается наружу на полпикселя
    poly = Polygon(np.c_[(mid - c[:, 0]) * k, (zero - c[:, 1]) * k]).buffer(k / 2, join_style="mitre")
    poly = poly.intersection(box(0, -1e3, 1e3, 1e3))
    if poly.geom_type != "Polygon":
        poly = max(poly.geoms, key=lambda q: q.area)
    return poly.simplify(k / 2)


def build(pdf_dir: str | Path, out_dir: str | Path) -> list[dict]:
    out = resolve(out_dir)
    (out / "positions").mkdir(parents=True, exist_ok=True)
    index = []
    for p in plates(pdf_dir):
        e = extract(p)
        at = (e["mid"], e["zero"], e["mm_per_px"])
        geo = [("gray_matter", to_polygons(e["gm"], *at)[0])]
        geo += [("gray_island", q) for q in to_polygons(e["islands"], *at)]
        if e["cord"] is not None:
            geo.append(("cord", to_polygons(e["cord"], *at)[0]))
        area = {n: 2 * sum(q.area for k, q in geo if k.startswith(n)) for n in ("gray", "cord")}
        feats = [{"type": "Feature", "geometry": mapping(q),
                  "properties": {"name": k, "level": "A0", "origin": "atlas"}} for k, q in geo]
        (out / "positions" / f"{p.id}.geojson").write_text(json.dumps(
            {"type": "FeatureCollection", "features": feats}), encoding="utf-8")
        index.append({"id": p.id, "segment": p.segment, "part": p.part, "file": p.file, "page": p.page,
                      "mm_per_px": round(e["mm_per_px"], 7), "mid_px": X0 + e["mid"], "zero_px": round(Y0 + e["zero"], 2),
                      "gray_mm2": round(area["gray"], 3), "cord_mm2": round(area["cord"], 3) or None, "flags": e["flags"]})
    index.sort(key=lambda r: (SEGMENTS.index(r["segment"]), "RMC".index(r["part"])))
    (out / "atlas.json").write_text(json.dumps({"source": SOURCE, "units": "mm", "sides": "half; areas are doubled",
                                                "status": "A0 извлечён автоматически, гистологом не проверен",
                                                "positions": index}, ensure_ascii=False, indent=1), encoding="utf-8")
    return index


def load(atlas_dir: str | Path) -> dict[str, dict]:
    root = resolve(atlas_dir)
    out = {}
    for r in json.loads((root / "atlas.json").read_text(encoding="utf-8"))["positions"]:
        fc = json.loads((root / "positions" / f"{r['id']}.geojson").read_text(encoding="utf-8"))
        out[r["id"]] = r | {f["properties"]["name"]: shape(f["geometry"]) for f in fc["features"] if f["properties"]["name"] != "gray_island"}
    return out
