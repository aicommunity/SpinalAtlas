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
STAGES = (1.0, 0.3, 0.1, 0.03, 0.01)  # сглаживание TPS версии 1 (для точного повтора 0.0.1/0.0.2)
STAGES_V2 = (1.0, 0.4, 0.18, 0.08, 0.035, 0.015, 0.007)
NORMAL_DECAY_V2 = 0.68
CANAL_SMOOTH_V2 = 0.2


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
    denom = float(src[:, 0] @ src[:, 0])
    a = float((src[:, 0] @ dst[:, 0]) / denom) if denom > 1e-12 else 1.0
    y = np.linalg.lstsq(np.c_[src, np.ones(len(src))], dst[:, 1], rcond=None)[0]
    return np.array([[a, 0, 0], y])


class ExactTPS:
    """Точный тонкопластинчатый сплайн, восстанавливаемый из transforms.json без переобучения."""

    def __init__(self, y: np.ndarray, shift: np.ndarray, scale: np.ndarray, coeffs: np.ndarray, powers: np.ndarray):
        self.y = np.asarray(y, float)
        self._shift = np.asarray(shift, float)
        self._scale = np.asarray(scale, float)
        self._coeffs = np.asarray(coeffs, float)
        self.powers = np.asarray(powers, int)

    def __call__(self, q: np.ndarray) -> np.ndarray:
        q = np.asarray(q, float)
        diff = q[:, None, :] - self.y[None, :, :]
        r = np.linalg.norm(diff, axis=2)
        phi = np.where(r > 0, r * r * np.log(np.where(r > 0, r, 1.0)), 0.0)
        qn = (q - self._shift) / self._scale
        poly = np.column_stack([np.prod(qn ** p, axis=1) for p in self.powers])
        n = len(self.y)
        return phi @ self._coeffs[:n] + poly @ self._coeffs[n:]

    def to_dict(self) -> dict:
        return {
            "y": np.round(self.y, 7).tolist(),
            "shift": self._shift.tolist(),
            "scale": self._scale.tolist(),
            "coeffs": self._coeffs.tolist(),
            "powers": self.powers.tolist(),
        }

    @classmethod
    def from_dict(cls, data: dict) -> ExactTPS:
        return cls(data["y"], data["shift"], data["scale"], data["coeffs"], data["powers"])


class Transform:
    """Атлас -> срез. Прямое преобразование, сериализация и численно построенное обратное."""

    def __init__(self, scale: float, affine: np.ndarray, tps):
        self.scale, self.affine, self.tps = float(scale), np.asarray(affine, float), tps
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

    def to_dict(self) -> dict:
        tps_data = None
        if self.tps is not None:
            if isinstance(self.tps, ExactTPS):
                tps_data = self.tps.to_dict()
            else:
                tps_data = ExactTPS(self.tps.y, self.tps._shift, self.tps._scale, self.tps._coeffs, self.tps.powers).to_dict()
        return {"scale": self.scale, "affine": self.affine.tolist(), "stage": self.stage, "tps": tps_data}

    @classmethod
    def from_dict(cls, data: dict) -> Transform:
        tps = ExactTPS.from_dict(data["tps"]) if data.get("tps") is not None else None
        t = cls(float(data["scale"]), np.asarray(data["affine"], float), tps)
        t.stage = data.get("stage")
        return t


def fit(atlas_gm: Polygon, target: Polygon, n: int = 240, *, anchor_canal: bool = False, version: int = 2) -> Transform:
    """Соответствия ищутся по близости точек и направлению нормали в обе стороны.

    version=1 воспроизводит прежнюю схему 0.0.1/0.0.2; version=2 добавляет контроль Якобиана на аффинном этапе
    и у границы, затухающий вес нормалей и мягкую фиксацию канала (0, 0) при anchor_canal=True.
    """
    scale = float(np.sqrt(target.area / atlas_gm.area))
    a, na = _sample(atlas_gm, n)
    b, nb = _sample(target, n)
    a = a * scale
    unit = np.sqrt(target.area)

    def pairs(moved, normals, w):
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
        i, dst = pairs(moved, normals_of(moved), 0.35 * unit)
        cand = _affine(a[i], dst)
        if version < 2 or (cand[0, 0] > 0.2 and cand[1, 1] > 0.2 and cand[0, 0] * cand[1, 1] >= MIN_JACOBIAN):
            m = cand
    base = np.c_[a, np.ones(n)] @ m.T
    moved, best = base, Transform(scale, m, None)
    grid = _grid(atlas_gm)
    if version >= 2:
        eroded = atlas_gm.buffer(-0.01 * np.sqrt(atlas_gm.area))
        ring = np.array(eroded.exterior.coords) if eroded.geom_type == "Polygon" and not eroded.is_empty else a / scale
        check_pts = np.vstack([grid, ring[::6]])
        stages = STAGES_V2
    else:
        check_pts = grid
        stages = STAGES

    canal_base = np.array([[m[0, 2], m[1, 2]]])
    for idx_s, s in enumerate(stages):
        w = (max(0.05, 0.35 * (NORMAL_DECAY_V2 ** idx_s)) if version >= 2 else 0.35) * unit
        for _ in range(4):
            i, dst = pairs(moved, normals_of(moved), w)
            # у каждой точки атласа одно среднее соответствие
            cnt = np.bincount(i, minlength=n)[:, None]
            goal = np.c_[np.bincount(i, dst[:, 0], n), np.bincount(i, dst[:, 1], n)] / cnt
            goal[base[:, 0] < 0.01 * unit, 0] = 0
            if version >= 2 and anchor_canal:
                pts_in = np.vstack([base, canal_base])
                pts_out = np.vstack([goal, np.zeros((1, 2))])
                smooth = np.full(len(pts_in), s * unit ** 2, float)
                smooth[-1] = CANAL_SMOOTH_V2 * s * unit ** 2
                tps = RBFInterpolator(pts_in, pts_out, kernel="thin_plate_spline", smoothing=smooth)
            else:
                tps = RBFInterpolator(base, goal, kernel="thin_plate_spline", smoothing=s * unit ** 2)
            moved = tps(base)
        t = Transform(scale, m, tps)
        if _jacobian(t, check_pts).min() < MIN_JACOBIAN:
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
