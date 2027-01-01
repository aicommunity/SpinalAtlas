"""Единый расчёт морфометрических признаков на нормированных масках 161×161 (серое вещество + весь срез, дорсально вверх).

Заменяет дублирующиеся расчёты квантилей, моментов, полос и канонической нормализации доли серого вещества
между evidence, section_research (v1–v4) и sequence.
"""
from __future__ import annotations

import cv2
import numpy as np

from .segments import CAT

SIDE = 161
MID = SIDE // 2
GRID = np.arange(SIDE, dtype=float)
REGIONS = ("C", "T", "L", "S", "Co")
DEPT = np.repeat(np.arange(5), [8, 13, 7, 3, 2])
REG_SLICES = ((0, 8), (8, 21), (21, 28), (28, 31), (31, 33))
LEVELS = tuple(CAT)

BLOCKS = {
    "placement": ("height", "width", "location", "fraction", "top", "bottom", "bridge_y", "bridge_weight"),
    "axes": ("d0", "d1", "waist", "v1", "v0", "dorsal_slope", "ventral_slope", "angle_difference"),
    "distribution": ("ds0", "ds1", "ms", "vs1", "vs0", "h_d", "h_dm", "h_mv", "h_v", "skew", "kurt"),
    "outer": ("aspect", "outer_skew", "outer_kurt", "hull_d0", "hull_d1", "hull_m", "hull_v1", "hull_v0"),
}
ACTIVE_NAMES = BLOCKS["placement"] + BLOCKS["axes"]  # 16 ненулевых признаков (19 нулевых колонок atlas.npz отброшены)
ALL_HORN_NAMES = tuple(f for block in BLOCKS.values() for f in block)


def validate_masks(pairs: np.ndarray) -> np.ndarray:
    """Проверяет пакет булевых пар масок [n, 2, 161, 161] (серое вещество, весь срез)."""
    m = np.asarray(pairs)
    if m.ndim == 3 and m.shape == (2, SIDE, SIDE):
        m = m[None]
    if m.ndim != 4 or m.shape[1:] != (2, SIDE, SIDE) or len(m) == 0 or m.dtype != np.bool_:
        raise ValueError("Ожидается булев массив [n, 2, 161, 161] (серое вещество, весь срез), дорсально вверх")
    if (m[:, 0] & ~m[:, 1]).any() or np.any(m[:, 0].sum((1, 2)) < 20) or np.any((m[:, 1] & ~m[:, 0]).sum((1, 2)) < 20):
        raise ValueError("Нужны вложенные непустые маски серого вещества и всего среза")
    if (m[:, 1, (0, -1), :]).any() or (m[:, 1, :, (0, -1)]).any():
        raise ValueError("Внешний контур среза касается границы нормированного кадра")
    return m


def _moments_1d(w: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    s = w.sum(1)
    if (s <= 0).any():
        raise ValueError("Пустой профиль массы")
    u = w @ GRID / s
    z = GRID - u[:, None]
    std = np.sqrt((w * z * z).sum(1) / s)
    if np.min(std) < 0.5:
        raise ValueError("Вырожденный профиль массы")
    z = z / std[:, None]
    return u, std, (w * z * z * z).sum(1) / s, (w * z * z * z * z).sum(1) / s


def quantiles_1d(w: np.ndarray, qs: tuple[float, ...] | list[float]) -> np.ndarray:
    """Непрерывная линейная интерполяция квантилей по строкам 1D-профилей [n, 161]."""
    cs = w.cumsum(1)
    n = len(cs)
    out = []
    for f in qs:
        t = cs[:, -1] * f
        j = np.clip(np.sum(cs < t[:, None], 1), 0, SIDE - 1)
        ix = (np.arange(n), j)
        out.append(j + 0.5 - (cs[ix] - t) / np.maximum(w[ix], 1.0e-12))
    return np.array(out).T


def align_pairs(m: np.ndarray) -> np.ndarray:
    """Тонкое выравнивание поперечной оси серого вещества и всего среза вместе без перемасштабирования."""
    out = np.empty(m.shape, np.float32)
    for i, pair in enumerate(m):
        y, x = np.nonzero(pair[0])
        x = x - x.mean()
        y = y - y.mean()
        sx = x.std()
        if sx < 0.5 or y.std() < 0.5:
            raise ValueError("Вырожденная маска серого вещества")
        u = x
        for _ in range(2):
            weight = np.clip(u / (0.5 * sx), -1.0, 1.0)
            theta = np.clip(np.arctan2(y @ weight, x @ weight), -0.35, 0.35)
            u = x * np.cos(theta) + y * np.sin(theta)
        a = cv2.getRotationMatrix2D((float(MID), float(MID)), float(np.rad2deg(theta)), 1.0)
        for j in (0, 1):
            out[i, j] = cv2.warpAffine(pair[j].astype("float32"), a, (SIDE, SIDE), flags=cv2.INTER_LINEAR)
    return out


def _equal_area_slices(mask: np.ndarray, rows: np.ndarray) -> np.ndarray:
    edges = np.array([0.0, 0.20, 0.40, 0.60, 0.80, 1.0])
    cs = rows.cumsum(1)
    cuts = cs[:, -1, None] * edges
    f = np.clip(cuts[:, :, None] - cs[:, None, :] + rows[:, None, :], 0.0, rows[:, None, :])
    weights = np.diff(f, axis=1) / np.maximum(rows[:, None, :], 1.0e-10)
    return weights @ mask


def _horn_chunk(pair: np.ndarray, active_only: bool) -> np.ndarray:
    gm, cord = align_pairs(pair).transpose(1, 0, 2, 3).astype(float)
    cols, rows = gm.sum(1), gm.sum(2)
    oc, oy = cord.sum(1), cord.sum(2)
    x, w, _, _ = _moments_1d(cols)
    y, h, skew, kurt = _moments_1d(rows)
    X, W, _, _ = _moments_1d(oc)
    Y, H, osk, oku = _moments_1d(oy)
    q = quantiles_1d(rows, (0.025, 0.20, 0.40, 0.60, 0.80, 0.975))
    bridge = np.clip(0.45 - np.abs(GRID - x[:, None]) / w[:, None], 0.0, 0.30) / 0.30
    b = np.einsum("ijk,ik->ij", gm, bridge)
    by = (b @ GRID + y) / (b.sum(1) + 1.0)
    layout = np.column_stack([
        h / H, w / W, (y - Y) / H, rows.sum(1) / oy.sum(1),
        (q[:, 0] - Y) / H, (q[:, -1] - Y) / H, (by - Y) / H, b.sum(1) / rows.sum(1),
    ])
    weights = _equal_area_slices(gm, rows)
    weights /= weights.sum(2, keepdims=True)
    dist = np.abs(GRID - x[:, None]) / W[:, None]
    pos = np.einsum("ijk,ik->ij", weights, dist)
    da = pos[:, 0] - pos[:, 2]
    va = pos[:, 4] - pos[:, 2]
    axes = np.column_stack([pos, da, va, da - va])
    if active_only:
        return np.column_stack([layout, axes])
    spread = np.sqrt(np.maximum(np.einsum("ijk,ik->ij", weights, dist * dist) - pos * pos, 0.0))
    distribution = np.column_stack([spread, np.diff(q, axis=1)[:, [0, 1, 3, 4]] / h[:, None], skew, kurt])
    hull = _equal_area_slices(cord, oy)
    hull /= hull.sum(2, keepdims=True)
    hull = np.einsum("ijk,ik->ij", hull, np.abs(GRID - X[:, None]) / W[:, None])
    outer = np.column_stack([W / H, osk, oku, hull])
    return np.column_stack([layout, axes, distribution, outer])


def horn_features(pairs: np.ndarray, *, active_only: bool = True) -> np.ndarray:
    """Морфометрия рогов и положения серого вещества.

    active_only=True возвращает 16 активных признаков (без 19 нулевых колонок старой precision-матрицы);
    active_only=False возвращает все 35 признаков для обратной совместимости с v1–v3.
    """
    m = validate_masks(pairs)
    want = len(ACTIVE_NAMES) if active_only else len(ALL_HORN_NAMES)
    f = np.concatenate([_horn_chunk(m[i : i + 24], active_only) for i in range(0, len(m), 24)])
    if not np.isfinite(f).all() or f.shape != (len(m), want):
        raise ValueError("Некорректная морфометрия среза")
    return f


def match_fraction(pair: np.ndarray, fraction: float = 0.15, metric: str = "l1") -> np.ndarray:
    """Нормализует маску серого вещества по знаковому полю расстояний к единой доле площади (инвариантность к толщине окраски)."""
    g, o = pair
    if not g.any() or not o.any():
        raise ValueError("Пустая маска ткани")
    a = g.astype(np.uint8)
    kind = cv2.DIST_L1 if metric == "l1" else cv2.DIST_L2
    b = cv2.distanceTransform(a, kind, 3) - cv2.distanceTransform(1 - a, kind, 3)
    b -= np.sign(b) * 0.5
    b = cv2.GaussianBlur(b, (5, 5), 0.85)
    v = b[o].astype(float)
    target = len(v) * fraction
    z = np.partition(v, -int(np.ceil(target)))[-int(np.ceil(target))]
    for _ in range(10):
        spread = (v - z) / 1.6
        e = np.clip(spread + 0.5, 0, 1).sum() - target
        if abs(e) < 1.0e-5:
            break
        z += 1.6 * e / max(1, np.count_nonzero(abs(spread) < 0.5))
    return np.stack((np.clip((b - z) / 1.6 + 0.5, 0.0, 1.0) * o, o))


def band_properties(soft_masks: np.ndarray) -> tuple[np.ndarray, list[str]]:
    """Непрерывные геометрические характеристики мягких масок серого и белого вещества в одном кадре."""
    values = []
    keys: list[str] = []
    for j in range(0, len(soft_masks), 96):
        g, o = soft_masks[j : j + 96].transpose(1, 0, 2, 3).astype(float)
        f: dict[str, np.ndarray] = {}

        def centre(im):
            x0, sx, _, _ = _moments_1d(im.sum(1))
            y0, sy, ky, _ = _moments_1d(im.sum(2))
            return x0, y0, 4 * sx, 4 * sy, ky

        ox, oy, W, H, ok = centre(o)
        gx, gy, w, h, gk = centre(g)
        scale = np.sqrt(W * H)
        f["aspect"] = W / H
        f["outer_skew"] = ok
        f["shift"] = (gy - oy) / H
        f["skew"] = gk
        f["width"] = w / W
        f["height"] = h / H
        f["span"] = np.sqrt(w * h) / scale
        f["frac"] = g.sum((1, 2)) / o.sum((1, 2))

        def band(image, center, size, a, b):
            z = np.clip(np.minimum(GRID[None] + 0.5, (center + b * size)[:, None]) - np.maximum(GRID[None] - 0.5, (center + a * size)[:, None]), 0, 1)
            return np.einsum("ijk,ij->ik", image, z)

        top = quantiles_1d(g.sum(2), (0.01,))[:, 0]
        bottom = quantiles_1d(g.sum(2), (0.99,))[:, 0]
        hh = np.maximum(bottom - top, 1.0)
        f["gap"] = (top - oy) / H + 0.5
        f["floor"] = 0.5 - (bottom - oy) / H
        f["balance"] = ((top + bottom) / 2 - oy) / H
        f["ht"] = hh / H
        for k, a, b in (("d", 0.02, 0.32), ("m", 0.35, 0.65), ("v", 0.68, 0.98)):
            weights = band(g, top, hh, a, b)
            wsum = np.maximum(weights.sum(1), 1e-12)
            f[k + "_spread"] = 2 * (weights * abs(GRID[None] - gx[:, None])).sum(1) / wsum / W
            q95 = quantiles_1d(weights, (0.95,))[:, 0]
            q05 = quantiles_1d(weights, (0.05,))[:, 0]
            f[k + "_width"] = (q95 - q05) / W
            f[k + "_frac"] = wsum / g.sum((1, 2))
        f["d_v"] = f["d_spread"] / np.maximum(f["v_spread"], 1e-6)
        f["m_v"] = f["m_spread"] / np.maximum(f["v_spread"], 1e-6)
        f["v2"] = f["v_spread"] * 2 * f["m_width"] / np.maximum(f["d_width"] + f["v_width"], 1e-6)
        for k, a, b in (("oa", -0.45, -0.28), ("ob", -0.28, -0.12), ("oc", -0.12, 0.12), ("od", 0.12, 0.28), ("oe", 0.28, 0.45)):
            row = band(o, oy, H, a, b)
            f[k] = row.sum(1) / ((b - a) * H * W)
        keys = list(f.keys())
        values.append(np.stack(list(f.values()), 1))
    return np.concatenate(values), keys


def canonical_descriptors(pairs: np.ndarray, fraction: float = 0.15, metric: str = "l1") -> tuple[np.ndarray, list[str]]:
    """Инвариантные к толщине серого вещества дескрипторы (каноническая доля площади fraction)."""
    m = validate_masks(pairs)
    out, names = [], []
    for j in range(0, len(m), 48):
        soft = np.asarray([match_fraction(row, fraction, metric) for row in m[j : j + 48]])
        a, names = band_properties(soft)
        out.append(a)
    arr = np.concatenate(out)
    if not np.isfinite(arr).all():
        raise ValueError("Вырожденные канонические дескрипторы среза")
    return arr, names


def fold_shapes(pairs: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Независимо центрированные и сложенные по оси симметрии силуэты серого вещества и всего среза."""
    m = validate_masks(pairs)

    def _fold(mask: np.ndarray, scale: float) -> np.ndarray:
        mom = cv2.moments(mask.astype(np.uint8), True)
        area = mom["m00"]
        if min(area, mom["mu20"], mom["mu02"]) <= 0:
            raise ValueError("Вырожденное поперечное сечение")
        x, y = mom["m10"] / area, mom["m01"] / area
        sx, sy = scale / np.sqrt(mom["mu20"] / area), scale / np.sqrt(mom["mu02"] / area)
        mat = np.float32([[sx, 0, 40 - sx * x], [0, sy, 40 - sy * y]])
        im = cv2.warpAffine(mask.astype(np.float32), mat, (81, 81))
        folded = 0.5 * (im[:, 40:] + im[:, 40::-1])
        vec = cv2.GaussianBlur(folded, (0, 0), 1.0)[::2, ::2].ravel()
        return vec / max(float(np.linalg.norm(vec)), 1.0e-6)

    return np.stack([_fold(p[0], 13.0) for p in m]), np.stack([_fold(p[1], 16.0) for p in m])


def local_probes(pairs: np.ndarray):
    """Шесть 1-пиксельных сдвигов боковой границы серого вещества по третям (дорсальная/средняя/вентральная)."""
    m = validate_masks(pairs)
    gray = m[:, 0]
    rows = np.any(gray, axis=2)
    lo = rows.argmax(1)
    hi = SIDE - rows[:, ::-1].argmax(1)
    y = (GRID[None, :] + 0.5 - lo[:, None]) / np.maximum(hi - lo, 1)[:, None]
    xavg = gray.sum(1) @ GRID / np.maximum(gray.sum((1, 2)), 1.0)
    protect = np.abs(GRID[None] - xavg[:, None]) <= 4.0
    pad = np.pad(gray, ((0, 0), (0, 0), (1, 1)))
    for i, area in enumerate(("dorsal", "middle", "ventral")):
        take = ((y >= i / 3) & (y < (i + 1) / 3))[:, :, None] & ~protect[:, None]
        for op, sign in ((np.logical_and, "in"), (np.logical_or, "out")):
            value = op.reduce([pad[:, :, :-2], gray, pad[:, :, 2:]])
            new = m.copy()
            new[:, 0] = np.where(take, value, gray) & m[:, 1]
            yield f"{area}_{sign}", new


GM_ONLY_NAMES = (
    "aspect", "fill", "skew", "kurt", "bridge_y", "bridge_weight",
    "pos0", "pos1", "pos2", "pos3", "pos4",
    "spread0", "spread1", "spread2", "spread3", "spread4",
    "dorsal_slope", "ventral_slope", "angle_difference",
    "q_d", "q_dm", "q_mv", "q_v",
)


def gm_mask_from_polygon(poly, side: int = SIDE, span: int = 120) -> np.ndarray:
    """Растеризует выпрямленный полигон серого вещества (+y вверх -> дорсально вверх в маске [side, side])."""
    if poly is None or poly.is_empty:
        raise ValueError("Пустой полигон серого вещества")
    minx, miny, maxx, maxy = poly.bounds
    bw, bh = max(maxx - minx, 1e-6), max(maxy - miny, 1e-6)
    sc = float(span) / max(bw, bh)
    cx, cy = 0.5 * (minx + maxx), 0.5 * (miny + maxy)
    mid = side // 2
    canvas = np.zeros((side, side), dtype=np.uint8)
    parts = list(getattr(poly, "geoms", [poly]))
    for g in parts:
        if g.geom_type != "Polygon":
            continue
        ext = np.asarray(g.exterior.coords, float)
        pts = np.round(np.c_[mid + (ext[:, 0] - cx) * sc, mid - (ext[:, 1] - cy) * sc]).astype(np.int32)
        cv2.fillPoly(canvas, [pts], 1)
        for hole in g.interiors:
            hc = np.asarray(hole.coords, float)
            hpts = np.round(np.c_[mid + (hc[:, 0] - cx) * sc, mid - (hc[:, 1] - cy) * sc]).astype(np.int32)
            cv2.fillPoly(canvas, [hpts], 0)
    mask = canvas > 0
    if int(mask.sum()) < 20:
        raise ValueError("Вырожденная маска серого вещества")
    return mask


def gm_only_features(gm_masks: np.ndarray) -> np.ndarray:
    """23 масштабно-инвариантных морфометрических признака строго по маске серого вещества (без внешнего контура).

    Принимает булев массив [n, H, W] или [H, W] (дорсальная сторона сверху). Используется моделью v4_gm для NeuN.
    """
    arr = np.asarray(gm_masks)
    if arr.ndim == 2:
        arr = arr[None]
    if arr.ndim != 3 or len(arr) == 0:
        raise ValueError("Ожидается массив масок серого вещества [n, H, W]")
    arr = arr > 0
    aligned = np.empty((len(arr), SIDE, SIDE), dtype=np.float32)
    for i, g in enumerate(arr):
        ys, xs = np.nonzero(g)
        if len(ys) < 20:
            raise ValueError("Слишком маленькая маска серого вещества")
        y0, y1, x0, x1 = int(ys.min()), int(ys.max()), int(xs.min()), int(xs.max())
        crop = g[y0 : y1 + 1, x0 : x1 + 1].astype(np.uint8)
        ch, cw = crop.shape
        sc = 120.0 / max(ch, cw, 1)
        nh, nw = max(3, int(round(ch * sc))), max(3, int(round(cw * sc)))
        rs = cv2.resize(crop, (nw, nh), interpolation=cv2.INTER_NEAREST) > 0
        canvas = np.zeros((SIDE, SIDE), dtype=bool)
        oy, ox = (SIDE - nh) // 2, (SIDE - nw) // 2
        canvas[oy : oy + nh, ox : ox + nw] = rs
        yy, xx = np.nonzero(canvas)
        xc, yc = xx - xx.mean(), yy - yy.mean()
        sx = xc.std()
        if sx < 0.5 or yc.std() < 0.5:
            raise ValueError("Вырожденная маска серого вещества")
        u = xc
        for _ in range(2):
            wt = np.clip(u / (0.5 * sx), -1.0, 1.0)
            th = np.clip(np.arctan2(yc @ wt, xc @ wt), -0.35, 0.35)
            u = xc * np.cos(th) + yc * np.sin(th)
        mat = cv2.getRotationMatrix2D((float(MID), float(MID)), float(np.rad2deg(th)), 1.0)
        aligned[i] = cv2.warpAffine(canvas.astype(np.float32), mat, (SIDE, SIDE), flags=cv2.INTER_LINEAR)

    gm_f = aligned.astype(float)
    cols, rows = gm_f.sum(1), gm_f.sum(2)
    x, w, _, _ = _moments_1d(cols)
    y, h, skew, kurt = _moments_1d(rows)
    q = quantiles_1d(rows, (0.025, 0.20, 0.40, 0.60, 0.80, 0.975))
    qx = quantiles_1d(cols, (0.025, 0.975))
    bridge = np.clip(0.45 - np.abs(GRID - x[:, None]) / w[:, None], 0.0, 0.30) / 0.30
    b = np.einsum("ijk,ik->ij", gm_f, bridge)
    by = (b @ GRID + y) / (b.sum(1) + 1.0)
    fill = rows.sum(1) / (np.maximum(qx[:, 1] - qx[:, 0], 1.0) * np.maximum(q[:, -1] - q[:, 0], 1.0))
    sl = _equal_area_slices(gm_f, rows)
    sl /= np.maximum(sl.sum(2, keepdims=True), 1e-8)
    dist = np.abs(GRID - x[:, None]) / w[:, None]
    pos = np.einsum("ijk,ik->ij", sl, dist)
    spread = np.sqrt(np.maximum(np.einsum("ijk,ik->ij", sl, dist * dist) - pos * pos, 0.0))
    da = pos[:, 0] - pos[:, 2]
    va = pos[:, 4] - pos[:, 2]
    qdiff = np.diff(q, axis=1)[:, [0, 1, 3, 4]] / h[:, None]
    feats = np.column_stack([w / h, fill, skew, kurt, (by - y) / h, b.sum(1) / rows.sum(1), pos, spread, da, va, da - va, qdiff])
    if not np.isfinite(feats).all() or feats.shape != (len(arr), len(GM_ONLY_NAMES)):
        raise ValueError("Некорректная GM-only морфометрия среза")
    return feats
