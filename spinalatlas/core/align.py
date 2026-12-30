"""Единое выравнивание оси симметрии среза (до ±35°).

Объединяет поиск наклона вокруг известного канала (миелин), поиск оси симметрии
по маске (outline) и выпрямление замкнутого контура (NeuN, 3D-модель Harnie).
"""
from __future__ import annotations

import cv2
import numpy as np
from shapely.affinity import translate
from shapely.geometry import LineString, Polygon

MAX_TILT_DEG = 35.0
TILT_WARN_DEG = 30.0


def _canal_symmetry(gm: np.ndarray, canal: tuple[float, float], angle: float) -> float:
    h, w = gm.shape
    m = cv2.getRotationMatrix2D(canal, angle, 1)
    m[0, 2] += w - canal[0]
    r = cv2.warpAffine(gm, m, (2 * w + 1, h), flags=cv2.INTER_NEAREST) > 0
    f = r[:, ::-1]
    union = int((r | f).sum())
    return float((r & f).sum() / union) if union > 0 else 0.0


def tilt_around_canal(gm: np.ndarray, canal: tuple[float, float], *, max_deg: float = MAX_TILT_DEG, step: float = 0.5) -> tuple[float, float]:
    """Наклон срединной линии в градусах вокруг канала и зеркальная симметрия маски."""
    if not gm.any():
        return 0.0, 0.0
    if max_deg <= 12.0:
        best = (-1.0, 0.0)
        for a in np.arange(-max_deg, max_deg + 1e-6, step):
            best = max(best, (_canal_symmetry(gm, canal, float(a)), float(a)))
        return best[1], best[0]

    # Грубый проход на уменьшенной маске, затем уточнение вокруг двух лучших пиков в полном разрешении.
    h, w = gm.shape
    scale = min(1.0, 280.0 / max(w, 1))
    small = cv2.resize(gm, None, fx=scale, fy=scale, interpolation=cv2.INTER_NEAREST) if scale < 1.0 else gm
    sc = (canal[0] * scale, canal[1] * scale)
    coarse_angles = np.arange(-max_deg, max_deg + 1e-6, 2.0)
    coarse = [(_canal_symmetry(small, sc, float(a)), float(a)) for a in coarse_angles]
    peaks: list[float] = []
    for _, a in sorted(coarse, reverse=True):
        if all(abs(a - p) >= 6.0 for p in peaks):
            peaks.append(a)
            if len(peaks) >= 2:
                break
    best = (-1.0, 0.0)
    seen: set[float] = set()
    for center in peaks or [0.0]:
        lo = max(-max_deg, center - 2.5)
        hi = min(max_deg, center + 2.5)
        for a in np.arange(lo, hi + 1e-6, step):
            af = round(float(a), 4)
            if af in seen:
                continue
            seen.add(af)
            best = max(best, (_canal_symmetry(gm, canal, af), af))
    return best[1], best[0]


def symmetry_axis(mask: np.ndarray, small: int = 260, max_deg: float = MAX_TILT_DEG) -> tuple[float, float, tuple[float, float]]:
    """Ось зеркальной симметрии произвольной маски: (симметрия, наклон в град., точка (x, y) в пикселях mask)."""
    f = small / max(1, mask.shape[1])
    s = cv2.resize(mask.astype(np.float32), None, fx=f, fy=f, interpolation=cv2.INTER_AREA)
    h, w = s.shape
    q = cv2.moments(s)
    if q["m00"] <= 0:
        return 0.0, 0.0, (float(mask.shape[1] / 2), float(mask.shape[0] / 2))
    c = (q["m10"] / q["m00"], q["m01"] / q["m00"])

    def score(angle: float) -> tuple[float, float, float]:
        r = cv2.warpAffine(s, cv2.getRotationMatrix2D(c, angle, 1), (w, h))
        energy = float((r * r).sum())
        if energy <= 0:
            return (-1.0, angle, c[0])
        ft = np.fft.rfft(r, 2 * w, 1)
        own = np.fft.irfft(ft * ft, 2 * w, 1).sum(0)
        return (float(own.max() / energy), angle, int(own.argmax()) / 2)

    if max_deg <= 15.0:
        best = max((score(float(a)) for a in np.arange(-max_deg, max_deg + 1e-6, 1.0)), default=(-1.0, 0.0, c[0]))
    else:
        coarse = [score(float(a)) for a in np.arange(-max_deg, max_deg + 1e-6, 3.0)]
        peaks: list[float] = []
        for _, a, _ in sorted(coarse, reverse=True):
            if all(abs(a - p) >= 6.0 for p in peaks):
                peaks.append(a)
                if len(peaks) >= 2:
                    break
        best = (-1.0, 0.0, c[0])
        for center in peaks or [0.0]:
            lo, hi = max(-max_deg, center - 3.0), min(max_deg, center + 3.0)
            for a in np.arange(lo, hi + 1e-6, 1.0):
                best = max(best, score(float(a)))
    same, tilt, x = (0.0, 0.0, c[0]) if best[0] < 0 else best
    p = cv2.invertAffineTransform(cv2.getRotationMatrix2D(c, tilt, 1)) @ [x, c[1], 1]
    return same, tilt, (float(p[0] / f), float(p[1] / f))


def upright_contour(contour: np.ndarray, px: float = 40.0, max_deg: float = 40.0) -> tuple[Polygon, float, float, float, float]:
    """Поворачивает контур осью симметрии вертикально; начало — середина спайки на оси."""
    c = np.asarray(contour, float)
    r = max(float(np.abs(c).max()) * 1.5, 1e-6)
    n = max(17, int(2 * r * px) | 1)
    best = (-1.0, 0.0, 0.0)
    for step, span, around in ((4.0, max_deg, 0.0), (1.0, 4.0, None)):
        for a in np.arange(-span, span + 0.1, step) + (best[1] if around is None else around):
            t = np.radians(a)
            q = c @ np.array([[np.cos(t), np.sin(t)], [-np.sin(t), np.cos(t)]])
            m = np.zeros((n, n), np.uint8)
            cv2.fillPoly(m, [np.round(q * px + n // 2).astype(np.int32)], 1)
            cols = m.sum(0).astype(float)
            total = cols.sum()
            if total <= 0:
                continue
            f, b = (np.fft.rfft(arr, 2 * n, axis=1) for arr in (m, m[:, ::-1]))
            g = np.fft.irfft((f * np.conj(b)).sum(0), 2 * n)
            k = int(np.argmax(g))
            inter = g[k]
            k = k - 2 * n if k > n else k
            denom = 2 * total - inter
            if denom > 0:
                best = max(best, (float(inter / denom), float(a), k / 2 / px))
    sym, a, dx = (0.0, 0.0, 0.0) if best[0] < 0 else best
    t = np.radians(a)
    p = Polygon(c @ np.array([[np.cos(t), np.sin(t)], [-np.sin(t), np.cos(t)]]) - [dx, 0]).buffer(0)
    if getattr(p, "geoms", None):
        p = max((g for g in p.geoms if g.geom_type == "Polygon"), key=lambda g: g.area)
    y0, y1 = p.bounds[1], p.bounds[3]
    line = p.intersection(LineString([(0, y0 - 1), (0, y1 + 1)]))
    y = line.centroid.y if not line.is_empty else p.centroid.y
    return translate(p, 0, -y), sym, a, dx, y
