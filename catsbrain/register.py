"""Совмещение половины серого вещества атласа со срезом: подобие -> аффинное -> TPS со сглаживанием.

Обе формы заданы в одной системе: x — от срединной линии латерально, y — дорсально, начало в центре канала.
Используется только контур, поэтому внутренние границы на срезе не «подтягиваются» к атласу.
"""
from __future__ import annotations

import numpy as np
import shapely
from scipy.interpolate import RBFInterpolator
from scipy.spatial import cKDTree
from shapely.geometry import Polygon
from shapely.geometry.polygon import orient

MIN_JACOBIAN = 0.2  # местное сжатие площади сильнее чем в 5 раз считается началом складки
STAGES = (1.0, 0.3, 0.1, 0.03, 0.01)  # сглаживание TPS от жёсткого к гибкому


def _sample(p: Polygon, n: int) -> tuple[np.ndarray, np.ndarray]:
    """Точки контура через равные расстояния и внешние нормали."""
    ring = orient(p).exterior
    t = np.arange(n) * ring.length / n
    xy = np.array([ring.interpolate(v).coords[0] for v in t])
    h = ring.length / n
    a = np.array([ring.interpolate((v - h) % ring.length).coords[0] for v in t])
    b = np.array([ring.interpolate((v + h) % ring.length).coords[0] for v in t])
    d = (b - a) / (np.linalg.norm(b - a, axis=1, keepdims=True) + 1e-12)
    return xy, np.c_[d[:, 1], -d[:, 0]]


def _affine(src, dst) -> np.ndarray:
    """x' = a*x (срединная линия остаётся на месте), y' = b*x + c*y + d."""
    a = (src[:, 0] @ dst[:, 0]) / (src[:, 0] @ src[:, 0])
    y = np.linalg.lstsq(np.c_[src, np.ones(len(src))], dst[:, 1], rcond=None)[0]
    return np.array([[a, 0, 0], y])


class Transform:
    """Атлас -> срез. Прямое преобразование и численно построенное обратное."""

    def __init__(self, scale: float, affine: np.ndarray, tps: RBFInterpolator | None):
        self.scale, self.affine, self.tps = scale, affine, tps
        self._inv = None
        self.stage = None  # сглаживание последней принятой ступени, None — только аффинное

    def linear(self, xy):
        q = np.asarray(xy, float) * self.scale
        return np.c_[q, np.ones(len(q))] @ self.affine.T

    def __call__(self, xy):
        q = self.linear(xy)
        return q if self.tps is None else self.tps(q)

    def inverse(self, pts, support: np.ndarray):
        """support — точки атласа, на которых строится обратное преобразование."""
        if self._inv is None:
            self._inv = RBFInterpolator(self(support), support, kernel="thin_plate_spline", neighbors=min(60, len(support)))
        return self._inv(np.asarray(pts, float))


def fit(atlas_gm: Polygon, target: Polygon, n: int = 240) -> Transform:
    """Соответствия ищутся по близости точек и направлению нормали в обе стороны."""
    scale = float(np.sqrt(target.area / atlas_gm.area))
    a, na = _sample(atlas_gm, n)
    b, nb = _sample(target, n)
    a = a * scale
    unit = np.sqrt(target.area)
    w = 0.35 * unit

    def pairs(moved, normals):
        ka, kb = np.c_[moved, w * normals], np.c_[b, w * nb]
        i = cKDTree(kb).query(ka)[1]
        j = cKDTree(ka).query(kb)[1]
        return np.r_[np.arange(n), j], np.r_[b[i], b]

    def normals_of(p):
        d = np.roll(p, -1, 0) - np.roll(p, 1, 0)
        d /= np.linalg.norm(d, axis=1, keepdims=True) + 1e-12
        return np.c_[d[:, 1], -d[:, 0]]

    m = np.array([[1.0, 0, 0], [0, 1.0, 0]])
    for _ in range(25):
        moved = np.c_[a, np.ones(n)] @ m.T
        i, dst = pairs(moved, normals_of(moved))
        m = _affine(a[i], dst)
    base = np.c_[a, np.ones(n)] @ m.T
    moved, best = base, Transform(scale, m, None)
    grid = _grid(atlas_gm)
    for s in STAGES:
        for _ in range(4):
            i, dst = pairs(moved, normals_of(moved))
            # у каждой точки атласа одно среднее соответствие
            cnt = np.bincount(i, minlength=n)[:, None]
            goal = np.c_[np.bincount(i, dst[:, 0], n), np.bincount(i, dst[:, 1], n)] / cnt
            goal[base[:, 0] < 0.01 * unit, 0] = 0
            tps = RBFInterpolator(base, goal, kernel="thin_plate_spline", smoothing=s * unit ** 2)
            moved = tps(base)
        t = Transform(scale, m, tps)
        if _jacobian(t, grid).min() < MIN_JACOBIAN:
            break  # дальше только гибче: остаётся предыдущая ступень
        best, best.stage = t, s
    return best


def _grid(p: Polygon) -> np.ndarray:
    x0, y0, x1, y1 = p.bounds
    g = np.stack(np.meshgrid(np.linspace(x0, x1, 40), np.linspace(y0, y1, 60)), -1).reshape(-1, 2)
    return g[shapely.contains_xy(p, g[:, 0], g[:, 1])]


def _jacobian(t, g: np.ndarray) -> np.ndarray:
    """Местное изменение площади относительно подобия; отрицательное значение — складка."""
    e = 1e-3 * np.ptp(g[:, 0])
    dx, dy = (t(g + v) - t(g) for v in (np.array([e, 0]), np.array([0, e])))
    return (dx[:, 0] * dy[:, 1] - dx[:, 1] * dy[:, 0]) / e ** 2 / t.scale ** 2


def quality(t: Transform, atlas_gm: Polygon, target: Polygon) -> dict:
    """Расхождение контуров, величина деформации сверх аффинной, складки и ошибка обращения."""
    width = target.bounds[2] - target.bounds[0]
    a, _ = _sample(atlas_gm, 240)
    b, _ = _sample(target, 240)
    warped = t(a)
    gap = np.r_[cKDTree(b).query(warped)[0], cKDTree(warped).query(b)[0]]
    g = _grid(atlas_gm)
    jac = _jacobian(t, g)
    bend = np.linalg.norm(t(g) - t.linear(g), axis=1)
    back = np.linalg.norm(t.inverse(t(g), np.r_[g, a]) - g, axis=1)
    p = Polygon(warped).buffer(0)
    return {"contour_dice": float(2 * p.intersection(target).area / (p.area + target.area)),
            "contour_gap_median": float(np.median(gap) / width), "contour_gap_p95": float(np.percentile(gap, 95) / width),
            "bend_median": float(np.median(bend) / width), "bend_max": float(bend.max() / width),
            "stage": t.stage, "jacobian_min": float(jac.min()), "jacobian_max": float(jac.max()),
            "inverse_error_max": float(back.max() * t.scale / width)}
