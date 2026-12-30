"""Где лежат мотонейроны: области по фотографиям ChAT из атласа 2022 года, все 84 позиции.

python -m spinalatlas.build.motor_map [файл.json]
ChAT окрашивает холинергические клетки, в вентральном роге это мотонейроны. Фотография ложится на схему той же страницы
по краю среза; пластина IX в этом не участвует, поэтому ею можно проверять ответ. Отдельные клетки поиск находит недостаточно
точно (F1 0,82 при нужных 0,85), поэтому в файл идут только области.
"""
from __future__ import annotations

import json
import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import cv2
import numpy as np
import shapely
from scipy import ndimage as ndi
from scipy.optimize import minimize
from shapely.geometry import Polygon

from ..core import atlas, regions, register
from ..core.paths import RESOURCES

OUT = RESOURCES / "sources" / "veshchitskii2022-chat.json"
Y0, Y1, X0, X1 = 1040, 1925, 745, 1390  # фотография ChAT на странице 1494x1931, масштаб тот же, что у схемы
UP = 3
THICK, DARK = 1.7, 26  # радиус, тоньше которого тело клетки не бывает (точки), и насколько оно темнее фона
THIN, BLACK = 1.25, 52  # мелкая, но очень тёмная клетка
AREA, CONTRAST = (13, 170), 14  # точек; крупнее бывают только пучки волокон
FLOOR, MIDLINE = -0.15, 0.1  # мм: вентральный рог начинается под каналом и не доходит до средней линии
RAISED = ("C6", "C7", "C8", "L6", "L7", "S1")  # в утолщениях боковая группа поднимается до уровня канала
VISCERAL = ("IML", "SPN", "IMM", "CN", "X")  # там холинергические клетки — не мотонейроны мышц
STEP, SPREAD, SHARE = 0.01, 0.1, 0.9  # мм, мм и доля плотности внутри области


def _disk(r: float) -> np.ndarray:
    n = int(np.ceil(r))
    y, x = np.ogrid[-n:n + 1, -n:n + 1]
    return (x * x + y * y <= r * r + 0.3).astype(np.uint8)


def photo(page: np.ndarray) -> np.ndarray:
    p = page[Y0:Y1, X0:X1].copy()
    if p[75:80, :150].min() > 200:
        p[:75, :150] = 255  # подпись «ChAT»
    return p


def tissue(p: np.ndarray) -> np.ndarray:
    t = cv2.morphologyEx((cv2.GaussianBlur(p, (0, 0), 2.5) < 249).astype(np.uint8), cv2.MORPH_CLOSE, np.ones((15, 15), np.uint8))
    _, lab, stats, _ = cv2.connectedComponentsWithStats(t)
    m = cv2.copyMakeBorder((lab == 1 + np.argmax(stats[1:, 4])).astype(np.uint8), 3, 3, 3, 3, cv2.BORDER_CONSTANT, value=0)
    out = m.copy()
    cv2.floodFill(out, None, (0, 0), 1)
    return cv2.morphologyEx(((out == 0) | (m > 0)).astype(np.uint8)[3:-3, 3:-3], cv2.MORPH_OPEN, np.ones((21, 21), np.uint8))


def place(p: np.ndarray, pos: dict) -> tuple[tuple[float, float, float, float], float]:
    """Где на фотографии начало координат схемы и как растянуты оси; вторым — совпадение по краю среза."""
    t, ring = tissue(p), np.array(pos["cord"].exterior.coords) / pos["mm_per_px"]
    edge = np.where(t.any(0))[0].max()

    def same(z) -> float:
        x, y, sx, sy = z
        m = np.zeros(p.shape, np.uint8)
        cv2.fillPoly(m, [np.round(np.c_[x - ring[:, 0] * sx, y - ring[:, 1] * sy] * 16).astype(np.int32)], 1, shift=4)
        w = int(min(x, edge))  # за средней линией схемы нет
        a, b = m[:, :w] > 0, t[:, :w] > 0
        return (a & b).sum() / ((a | b).sum() + 1)

    cx, cy = X1 - X0 - 75, pos["zero_px"] - 100
    z = max(((cx + dx, cy + dy, 1, 1) for dx in range(-90, 60, 10) for dy in range(-110, 120, 10)), key=same)
    for step in (4, 1):
        for _ in range(6):
            q = max(((z[0] + i * step, z[1] + j * step, 1, 1) for i in (-1, 0, 1) for j in (-1, 0, 1)), key=same)
            if q == z:
                break
            z = q
    move = lambda q: (z[0] + q[0] * 10, z[1] + q[1] * 10, 1 + q[2] * 0.05, 1 + q[3] * 0.05)
    r = minimize(lambda q: 0.002 * (q[2] ** 2 + q[3] ** 2) - same(move(q)), np.zeros(4), method="Nelder-Mead",
                 options={"initial_simplex": np.vstack([np.zeros(4), np.eye(4) * 0.6]), "maxiter": 300, "xatol": 0.01, "fatol": 1e-5})
    return move(r.x), float(same(move(r.x)))


def find(p: np.ndarray) -> np.ndarray:
    """Тела клеток на фотографии: темнее фона и своего окружения и толще отростков. Точки, пиксели фотографии."""
    from skimage.segmentation import watershed
    d = np.clip(cv2.GaussianBlur(cv2.medianBlur(p, 75).astype(np.float32), (0, 0), 6) - p, 0, 255)
    d[tissue(p) == 0] = 0
    b = cv2.GaussianBlur(cv2.resize(d, None, fx=UP, fy=UP, interpolation=cv2.INTER_CUBIC), (0, 0), 1.8)
    m = np.zeros(b.shape, np.uint8)
    for r, level in ((THICK, DARK), (THIN, BLACK)):
        k = _disk(r * UP)
        m |= cv2.morphologyEx((cv2.morphologyEx(b, cv2.MORPH_OPEN, k) > level).astype(np.uint8), cv2.MORPH_OPEN, k)
    dist = cv2.distanceTransform(m, cv2.DIST_L2, 5)
    soft = cv2.GaussianBlur(dist, (0, 0), UP)
    lab = watershed(-dist, ndi.label((ndi.maximum_filter(soft, size=5 * UP) == soft) & (m > 0))[0].astype(np.int32), mask=m > 0)
    out, e = [], 3 * UP
    for i, s in enumerate(ndi.find_objects(lab), 1):
        if s is None:
            continue
        c = (lab[s] == i).astype(np.uint8)
        area = c.sum() / UP ** 2
        ring = max(cv2.findContours(c, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)[0], key=cv2.contourArea)
        if not AREA[0] <= area <= AREA[1] or len(ring) < 5:
            continue
        w, h = cv2.minAreaRect(ring)[1]
        if min(w, h) / max(w, h, 1) < (0.42 if area < 60 else 0.28):
            continue
        box = (slice(max(0, s[0].start - e), s[0].stop + e), slice(max(0, s[1].start - e), s[1].stop + e))
        me = (lab[box] == i).astype(np.uint8)
        near = (cv2.dilate(me, _disk(e)) > 0) & (cv2.dilate(me, _disk(UP)) == 0) & (lab[box] == 0)
        if b[s][c > 0].mean() - (np.median(b[box][near]) if near.sum() > 20 else 0) < CONTRAST:
            continue
        ys, xs = np.nonzero(c)
        out.append(((xs.mean() + s[1].start) / UP, (ys.mean() + s[0].start) / UP))
    return np.array(out).reshape(-1, 2)


def horn(pid: str, xy: np.ndarray, pos: dict) -> np.ndarray:
    """Вентральный рог для этой карты: по расстоянию от канала и средней линии, без пластин."""
    ok = (xy[:, 1] < FLOOR) & (xy[:, 0] > MIDLINE)
    if pid.split("_")[0] in RAISED:
        other = [r["polygon"] for r in regions.load(pid) if r["name"] in VISCERAL]
        near = shapely.contains_xy(shapely.union_all(other).buffer(0.15), xy[:, 0], xy[:, 1]) if other else np.zeros(len(xy), bool)
        ok |= (xy[:, 1] < 0.3) & (xy[:, 0] > pos["gray_matter"].bounds[2] / 2) & ~near
    return ok


def motoneurons(pid: str, page: np.ndarray, pos: dict) -> np.ndarray:
    """Клетки вентрального рога в координатах позиции, мм."""
    p = photo(page)
    (x, y, sx, sy), _ = place(p, pos)
    c = find(p)
    xy = np.c_[(x - c[:, 0]) / sx, (y - c[:, 1]) / sy] * pos["mm_per_px"]
    return xy[shapely.contains_xy(pos["gray_matter"].buffer(0.1), xy[:, 0], xy[:, 1]) & horn(pid, xy, pos)]


def area(pid: str, sets: list[np.ndarray], pos: dict) -> list[list[list[float]]]:
    """Самые плотные места, где лежит SHARE клеток; каждый набор (своя позиция и соседние) весит одинаково."""
    g = pos["gray_matter"]
    x0, y0 = g.bounds[0] - 0.3, g.bounds[1] - 0.3
    w, h = int((g.bounds[2] + 0.3 - x0) / STEP) + 1, int((g.bounds[3] + 0.3 - y0) / STEP) + 1
    total = np.zeros((h, w), np.float32)
    for q in sets:
        if len(q) < 3:
            continue
        u = np.round((q - [x0, y0]) / STEP).astype(int)
        u = u[(u >= 0).all(1) & (u[:, 0] < w) & (u[:, 1] < h)]
        one = np.zeros_like(total)
        np.add.at(one, (u[:, 1], u[:, 0]), 1)
        total += cv2.GaussianBlur(one, (0, 0), SPREAD / STEP) / len(q)
    inside = np.zeros((h, w), np.uint8)
    cv2.fillPoly(inside, [np.round((np.array(g.exterior.coords) - [x0, y0]) / STEP).astype(np.int32)], 1)
    grid = np.stack(np.meshgrid(np.arange(w) * STEP + x0, np.arange(h) * STEP + y0), -1).reshape(-1, 2)
    total *= inside * horn(pid, grid, pos).reshape(h, w)
    v = np.sort(total[total > 0])[::-1]
    m = total >= v[min(np.searchsorted(np.cumsum(v) / v.sum(), SHARE), len(v) - 1)]
    out = []
    for c in cv2.findContours(m.astype(np.uint8), cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)[0]:
        if cv2.contourArea(c) * STEP ** 2 >= 0.008:
            p = Polygon(c[:, 0] * STEP + [x0, y0]).buffer(0).simplify(0.006)
            out.append(np.array(max(getattr(p, "geoms", [p]), key=lambda q: q.area).exterior.coords).round(3).tolist())
    return out


def cells(pid: str) -> np.ndarray:
    return motoneurons(pid, next(atlas.plates([pid])).image, atlas.load()[pid])


def position(pid: str, found: dict[str, np.ndarray]) -> list[list[list[float]]]:
    """Область одной позиции: свои клетки и клетки соседних, перенесённые подгонкой контура серого вещества."""
    at = atlas.load()
    body = lambda k: regions.main_body(at[k]["gray_matter"], regions.load(k))
    # Файл veshchitskii2022-chat.json собран регистрацией v1; сохраняем воспроизводимость ресурса.
    return area(pid, [q if k == pid else register.fit(body(k), body(pid), version=1)(q) for k, q in found.items()], at[pid])


def near(pid: str) -> list[str]:
    ids = list(atlas.load())
    i = ids.index(pid)
    return ids[max(0, i - 1):i + 2]


def build(out: Path = OUT) -> dict:
    ids = list(atlas.load())
    with ProcessPoolExecutor() as ex:
        c = dict(zip(ids, ex.map(cells, ids)))
        found = dict(zip(ids, ex.map(position, ids, [{k: c[k] for k in near(i)} for i in ids])))
    d = {"format": "spinalatlas-source", "schema": 1, "id": out.stem, "title": "Где лежат мотонейроны", "source": atlas.SOURCE, "rights": "CC BY 4.0, нужна ссылка на статью",
         "about": "Области, где на фотографиях ChAT из атласа лежат мотонейроны. Какой мышце они принадлежат, по этой окраске не узнать. Одна взрослая кошка.",
         "check": "92 % найденных клеток лежат в пластине IX схемы или рядом с ней, случайная точка вентрального рога — в 50 % случаев. Клетки искала программа, гистолог их не просматривал.",
         "species": "кошка", "latin": "Felis catus", "age": "adult", "atlas": "veshchitskii2022", "units": "mm", "positions": {k: {"motor": [{"rings": v}]} for k, v in found.items()}}
    out.parent.mkdir(exist_ok=True)
    out.write_text(json.dumps(d, ensure_ascii=False, separators=(",", ":")) + "\n", encoding="utf-8", newline="\n")
    return d


if __name__ == "__main__":
    made = build(*map(Path, sys.argv[1:2]))
    print("позиций:", len(made["positions"]), "контуров:", sum(len(v["motor"][0]["rings"]) for v in made["positions"].values()))
