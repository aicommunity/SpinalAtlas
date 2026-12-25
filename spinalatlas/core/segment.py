"""Выделение среза, серого вещества и канала. Пока только окраска на миелин: белое вещество тёмное."""
from __future__ import annotations

import cv2
import numpy as np


def _disk(r: int) -> np.ndarray:
    return cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * r + 1, 2 * r + 1))


class NotFound(ValueError):
    """На снимке нет того, что должно быть. Текст говорит человеку, что делать."""


def _largest(mask: np.ndarray, what: str = "ткань среза") -> np.ndarray:
    n, lab, st, _ = cv2.connectedComponentsWithStats(mask.astype(np.uint8))
    if n < 2:
        raise NotFound(f"на снимке не найдено: {what}. Проверьте окраску и поворот среза. Если снимок верный, обведите серое вещество вручную")
    return (lab == 1 + np.argmax(st[1:, 4])).astype(np.uint8)


def _filled(ring, f: float, shape: tuple[int, int]) -> np.ndarray:
    m = np.zeros(shape, np.uint8)
    cv2.fillPoly(m, [np.round(np.asarray(ring, float) * f).astype(np.int32)], 1)
    return m


def myelin(img: np.ndarray, width: int = 1047, gray=None, center=None, edge=None) -> dict:
    """Порог Оцу и морфология на уменьшенном снимке. Радиусы заданы для ширины 1047 px.

    gray — край серого вещества, обведённый человеком, center — указанный им канал,
    edge — обведённый им край среза; всё в пикселях снимка.
    """
    f = width / img.shape[1]
    small = cv2.resize(img, None, fx=f, fy=f, interpolation=cv2.INTER_AREA)
    light = cv2.GaussianBlur(cv2.cvtColor(small, cv2.COLOR_BGR2LAB)[..., 0], (0, 0), 2)
    t, _ = cv2.threshold(light, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)

    if edge is not None:
        cord = _filled(edge, f, light.shape)
    else:
        white = _largest(cv2.morphologyEx((light < t).astype(np.uint8), cv2.MORPH_CLOSE, _disk(9)))
        cs, _ = cv2.findContours(white, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)
        cord = np.zeros_like(white)
        cv2.drawContours(cord, [max(cs, key=cv2.contourArea)], -1, 1, -1)
        cord = _largest(cv2.morphologyEx(cord, cv2.MORPH_OPEN, _disk(15)))

    auto = None
    try:
        gm = ((light >= t) & (cv2.erode(cord, _disk(8)) > 0)).astype(np.uint8)
        gm = _largest(cv2.morphologyEx(gm, cv2.MORPH_OPEN, _disk(5)), "серое вещество")
        auto = gm = 1 - _largest(1 - cv2.morphologyEx(gm, cv2.MORPH_CLOSE, _disk(9)))
    except NotFound:
        if gray is None:
            raise
    if gray is not None:
        gm = _filled(gray, f, light.shape)
        cord = np.maximum(cord, gm)  # обведённое человеком серое вещество не может лежать вне среза
    at = tuple(float(v) * f for v in center) if center is not None else canal(small, gm)
    return {"cord": cord, "gm": gm, "canal": at, "scale": f, "threshold": float(t), "auto": auto}


def canal(img: np.ndarray, gm: np.ndarray) -> tuple[float, float] | None:
    """Просвет канала: самая светлая округлая область у оси симметрии серого вещества."""
    m = cv2.moments(gm, True)
    cx = m["m10"] / m["m00"]
    xs = np.where(gm.any(0))[0]
    half = 0.05 * (xs.max() - xs.min())
    light = cv2.cvtColor(img, cv2.COLOR_BGR2LAB)[..., 0]
    inside = light[gm > 0]
    n, _, st, c = cv2.connectedComponentsWithStats(((light > np.percentile(inside, 97)) & (gm > 0)).astype(np.uint8))
    best, score = None, 0.0
    for i in range(1, n):
        x, y, w, h, area = st[i]
        if abs(c[i][0] - cx) > half or area < 2e-4 * gm.sum():
            continue
        s = area * area / (w * h) / max(w / h, h / w)  # крупная, компактная и не вытянутая
        if s > score:
            best, score = (float(c[i][0]), float(c[i][1])), s
    return best


def neun(cells: np.ndarray, shape: tuple[int, int], width: int = 900) -> dict:
    """Серое вещество на NeuN по расположению клеток: белое вещество от него по цвету почти не отличается.

    cells — центры клеток (x, y) в пикселях снимка, shape — его размер. Каждая клетка охватывает круг с радиусом
    около расстояния до соседей: в плотном дорсальном роге он мал, в вентральном велик. Одиночки отбрасываются.
    """
    from scipy.spatial import cKDTree
    f = width / shape[1]
    h, w = round(shape[0] * f), width
    p = cells * f
    d = cKDTree(p).query(p, 7)[0]
    alone = d[:, 3] > 0.075 * width
    r = np.clip(d[:, 6], 0.012 * width, 0.075 * width)
    pad = 80
    m = np.zeros((h + 2 * pad, w + 2 * pad), np.uint8)
    for (x, y), q in zip(p[~alone], r[~alone]):
        cv2.circle(m, (int(x) + pad, int(y) + pad), int(np.ceil(q)), 1, -1)
    m = _largest(cv2.morphologyEx(m, cv2.MORPH_CLOSE, _disk(10)))
    m = 1 - _largest(1 - m)
    # круги выступают за крайние клетки: снимаем местную половину радиуса
    near = np.full(m.shape, 0, np.float32)
    for (x, y), q in sorted(zip(map(tuple, p[~alone]), r[~alone]), key=lambda t: -t[1]):
        cv2.circle(near, (int(x) + pad, int(y) + pad), int(np.ceil(q)), float(q), -1)
    depth = cv2.distanceTransform(m, cv2.DIST_L2, 5)
    m = ((m > 0) & (depth > 0.6 * cv2.GaussianBlur(near, (0, 0), 5))).astype(np.uint8)
    m = _largest(cv2.morphologyEx(cv2.morphologyEx(m, cv2.MORPH_CLOSE, _disk(14)), cv2.MORPH_OPEN, _disk(6)))
    return {"gm": m[pad:-pad, pad:-pad], "scale": f}
