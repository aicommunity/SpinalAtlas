"""Контуры, найденные программой, в виде, удобном для правки: немногими точками, в пикселях снимка."""
from __future__ import annotations

import cv2
import numpy as np
from shapely.geometry import Polygon

from . import segment


def _ring(mask: np.ndarray, k: float) -> list[list[float]]:
    cs, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)
    p = Polygon(max(cs, key=cv2.contourArea)[:, 0] / k)
    p = (p if p.is_valid else max(getattr(p.buffer(0), "geoms", [p.buffer(0)]), key=lambda g: g.area)).simplify(1.2 / k)
    return np.round(np.array(p.exterior.coords)[:-1], 1).tolist()


def myelin(img: np.ndarray, how: str = "rules") -> dict:
    s = segment.myelin(img, how=how, trim_tongue=True)
    k = s["scale"]
    return {"xy": _ring(s["gm"], k), "cord": _ring(s["cord"], k), "canal": None if s["canal"] is None else [round(v / k, 1) for v in s["canal"]]}


def neun(cells: np.ndarray, shape: tuple[int, int]) -> dict:
    """cells — центры нейронов в пикселях того же снимка."""
    s = segment.neun(cells, shape)
    return {"xy": _ring(s["gm"], s["scale"]), "cord": None, "canal": None}
