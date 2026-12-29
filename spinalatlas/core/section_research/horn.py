"""Scale-free section or level from an individual dorsal-up gray/cord pair.


All region scores are similarities, not calibrated posterior probabilities.
"""

from functools import lru_cache

import cv2
import numpy as np

from ..paths import resolve

REGIONS = ("C", "T", "L", "S", "Co")
DEPT = np.repeat(np.arange(5), [8, 13, 7, 3, 2])
LEVELS = tuple(f"{p}{i + 1}" for p, n in zip(REGIONS, (8, 13, 7, 3, 2)) for i in range(n))
GRID = np.arange(161, dtype=float)
BLOCKS = {
    "placement": "height width location fraction top bottom bridge_y bridge_weight".split(),
    "axes": "d0 d1 waist v1 v0 dorsal_slope ventral_slope angle_difference".split(),
    "distribution": "ds0 ds1 ms vs1 vs0 h_d h_dm h_mv h_v skew kurt".split(),
    "outer": "aspect outer_skew outer_kurt hull_d0 hull_d1 hull_m hull_v1 hull_v0".split(),
}
NAMES = tuple(f for block in BLOCKS.values() for f in block)


def _validate(pairs):
    m = np.asarray(pairs)
    if m.ndim != 4 or m.shape[1:] != (2, 161, 161) or len(m) == 0 or m.dtype != np.bool_:
        raise ValueError("Expected boolean [n,2,161,161] pairs (gray,whole), dorsal up")
    if (m[:, 0] & ~m[:, 1]).any() or np.any(m[:, 0].sum((1, 2)) < 20) or np.any((m[:, 1] & ~m[:, 0]).sum((1, 2)) < 20):
        raise ValueError("Pair needs nested, nonempty gray and whole masks")
    if (m[:, 1, (0, -1), :]).any() or (m[:, 1, :, (0, -1)]).any():
        raise ValueError("Outer mask must not touch the frame")
    return m


def _mom(w):
    s = w.sum(1)
    if (s <= 0).any():
        raise ValueError("Empty mass profile")
    u = w @ GRID / s
    z = GRID - u[:, None]
    std = np.sqrt((w * z * z).sum(1) / s)
    if np.min(std) < 0.5:
        raise ValueError("Degenerate profile")
    z = z / std[:, None]
    return u, std, (w * z * z * z).sum(1) / s, (w * z * z * z * z).sum(1) / s


def _align(m):
    # Fit the transverse axis between gray-matter halves, gradually suppressing
    # pixels near the seam. One iteration corrects the seam direction itself.
    out = np.empty(m.shape, np.float32)
    for i, pair in enumerate(m):
        y, x = np.nonzero(pair[0])
        x = x - x.mean()
        y = y - y.mean()
        sx = x.std()
        if sx < 0.5 or y.std() < 0.5:
            raise ValueError("Degenerate gray mask")
        u = x
        for _ in range(2):
            weight = np.clip(u / (0.5 * sx), -1.0, 1.0)
            theta = np.clip(np.arctan2(y @ weight, x @ weight), -0.35, 0.35)
            u = x * np.cos(theta) + y * np.sin(theta)
        a = cv2.getRotationMatrix2D((80.0, 80.0), float(np.rad2deg(theta)), 1.0)
        # Rotate both fields together, no independent re-scaling.
        for j in (0, 1):
            out[i, j] = cv2.warpAffine(pair[j].astype("float32"), a, (161, 161), flags=cv2.INTER_LINEAR)
    return out


def _quantiles(w, q):
    cs = w.cumsum(1)
    n = len(cs)
    v = []
    for f in q:
        t = cs[:, -1] * f
        j = np.sum(cs < t[:, None], 1)
        ix = (np.arange(n), j)
        v.append(j + 0.5 - (cs[ix] - t) / np.maximum(w[ix], 1.0e-9))
    return np.array(v).T


def _slices(mask, rows):
    # Equal areas instead of fixed pixel rows. Split every boundary row exactly.
    edges = np.array([0.0, 0.20, 0.40, 0.60, 0.80, 1.0])
    cs = rows.cumsum(1)
    cuts = cs[:, -1, None] * edges
    f = np.clip(cuts[:, :, None] - cs[:, None, :] + rows[:, None, :], 0.0, rows[:, None, :])
    weights = np.diff(f, axis=1) / np.maximum(rows[:, None, :], 1.0e-10)
    return weights @ mask


def _chunk(pair):
    gm, cord = _align(pair).transpose(1, 0, 2, 3).astype(float)
    cols = gm.sum(1)
    rows = gm.sum(2)
    oc = cord.sum(1)
    oy = cord.sum(2)
    x, w, _, _ = _mom(cols)
    y, h, skew, kurt = _mom(rows)
    X, W, _, _ = _mom(oc)
    Y, H, osk, oku = _mom(oy)
    q = _quantiles(rows, (0.025, 0.20, 0.40, 0.60, 0.80, 0.975))
    # Soft midline weights use the central 30% of the gray transverse SD.
    bridge = np.clip(0.45 - np.abs(GRID - x[:, None]) / w[:, None], 0.0, 0.30) / 0.30
    b = np.einsum("ijk,ik->ij", gm, bridge)
    # A fallback at the vertical centroid is continuous if the bridge is open.
    by = (b @ GRID + y) / (b.sum(1) + 1.0)
    layout = np.column_stack([h / H, w / W, (y - Y) / H, rows.sum(1) / oy.sum(1), (q[:, 0] - Y) / H, (q[:, -1] - Y) / H, (by - Y) / H, b.sum(1) / rows.sum(1)])
    weights = _slices(gm, rows)
    weights /= weights.sum(2, keepdims=True)
    dist = np.abs(GRID - x[:, None]) / W[:, None]
    pos = np.einsum("ijk,ik->ij", weights, dist)
    spread = np.sqrt(np.maximum(np.einsum("ijk,ik->ij", weights, dist * dist) - pos * pos, 0.0))
    da = pos[:, 0] - pos[:, 2]
    va = pos[:, 4] - pos[:, 2]
    axes = np.column_stack([pos, da, va, da - va])
    distribution = np.column_stack([spread, np.diff(q, axis=1)[:, [0, 1, 3, 4]] / h[:, None], skew, kurt])
    hull = _slices(cord, oy)
    hull /= hull.sum(2, keepdims=True)
    hull = np.einsum("ijk,ik->ij", hull, np.abs(GRID - X[:, None]) / W[:, None])
    outer = np.column_stack([W / H, osk, oku, hull])
    return np.column_stack([layout, axes, distribution, outer])


def features(pairs):
    """One feature row per pair. Order and composition of batch have no effect."""
    m = _validate(pairs)
    f = np.concatenate([_chunk(m[i : i + 24]) for i in range(0, len(m), 24)])
    if not np.isfinite(f).all() or f.shape != (len(m), len(NAMES)):
        raise ValueError("Invalid morphology")
    return f


@lru_cache(maxsize=1)
def _load():
    with np.load(resolve("pkg:section/atlas.npz"), allow_pickle=False) as z:
        if list(z["names"]) != list(NAMES):
            raise ValueError("Incompatible atlas")
        return {k: z[k] for k in ("mean", "precision", "target", "temperature")}


def _evaluate(f, model):
    d = f[:, None, :] - model["mean"][None]
    z = np.maximum(((d @ model["precision"]) * d).sum(2), 0.0)
    # All levels have equal prior mass, including those with three tracings.
    t = model["target"]
    logit = -0.5 * (z - z.min(1, keepdims=True)) / float(model["temperature"])
    kernel = np.exp(np.maximum(logit, -200.0)) / np.bincount(t, minlength=33)[t]
    score = kernel @ np.eye(33)[t]
    score /= score.sum(1, keepdims=True)
    p = score @ np.eye(5)[DEPT]
    region = p.argmax(1)
    other = np.sort(p, axis=1)
    level = (score * (DEPT[None, :] == region[:, None])).argmax(1)
    support = p[:, 0] + p[:, 2]
    return dict(
        region=region, level=level, prob=p, profile=score, cl=(p[:, 2] - p[:, 0]) / support, support=support, gap=other[:, -1] - other[:, -2], distance=z.min(1)
    )


def predict(pairs):
    """Return region and level indices from 0, plus relative similarity scores."""
    return _evaluate(features(pairs), _load())
