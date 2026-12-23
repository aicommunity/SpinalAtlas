"""Выделение среза, серого вещества и канала. Пока только окраска на миелин: белое вещество тёмное."""
from __future__ import annotations

import cv2
import numpy as np


def _disk(r: int) -> np.ndarray:
    return cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * r + 1, 2 * r + 1))


def _largest(mask: np.ndarray) -> np.ndarray:
    _, lab, st, _ = cv2.connectedComponentsWithStats(mask.astype(np.uint8))
    return (lab == 1 + np.argmax(st[1:, 4])).astype(np.uint8)


def myelin(img: np.ndarray, width: int = 1047) -> dict:
    """Порог Оцу и морфология на уменьшенном снимке. Радиусы заданы для ширины 1047 px."""
    f = width / img.shape[1]
    small = cv2.resize(img, None, fx=f, fy=f, interpolation=cv2.INTER_AREA)
    light = cv2.GaussianBlur(cv2.cvtColor(small, cv2.COLOR_BGR2LAB)[..., 0], (0, 0), 2)
    t, _ = cv2.threshold(light, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)

    white = _largest(cv2.morphologyEx((light < t).astype(np.uint8), cv2.MORPH_CLOSE, _disk(9)))
    cs, _ = cv2.findContours(white, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)
    cord = np.zeros_like(white)
    cv2.drawContours(cord, [max(cs, key=cv2.contourArea)], -1, 1, -1)
    cord = _largest(cv2.morphologyEx(cord, cv2.MORPH_OPEN, _disk(15)))

    gm = ((light >= t) & (cv2.erode(cord, _disk(8)) > 0)).astype(np.uint8)
    gm = _largest(cv2.morphologyEx(gm, cv2.MORPH_OPEN, _disk(5)))
    gm = 1 - _largest(1 - cv2.morphologyEx(gm, cv2.MORPH_CLOSE, _disk(9)))
    return {"cord": cord, "gm": gm, "canal": canal(small, gm), "scale": f, "threshold": float(t)}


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
