"""Atlas-local evidence for spinal levels. Inference uses only NumPy and reference.csv.

Atlas coordinates grow rostrally, observed distances caudally. The local profile
is a normalized likelihood under equal level priors, not a calibrated probability
of an anatomical diagnosis. No series start, filename or level is required.
"""

import csv
from functools import lru_cache

import numpy as np

from ..paths import RESOURCES
from ..segments import CAT

SEGMENTS = tuple(CAT)

GRID = np.array([-30.0, -24.0, -20.0, -16.0, -12.0, -8.0, -4.0, 0.0, 4.0, 8.0, 12.0, 16.0, 20.0, 24.0, 30.0])
SIGMA = np.array([0.025, 0.055])
MAX_GAP = 8.0
MIN_SPAN = 12.0


@lru_cache(maxsize=1)
def reference():
    with (RESOURCES / "sequence" / "reference.csv").open(encoding="utf-8-sig") as f:
        rows = list(csv.DictReader(f, delimiter=";"))
    if tuple(dict.fromkeys(r["level"] for r in rows)) != SEGMENTS:
        raise ValueError("Нарушен порядок уровней в таблице измерений")
    return rows


@lru_cache(maxsize=1)
def _templates():
    rows = reference()

    def val(k):
        return np.array([float(r[k]) for r in rows])

    z = val("s_mm")[::-1]
    y = np.log(np.column_stack([val("white"), val("gray")])[::-1])
    cv = np.column_stack([val(c + "_sd") / val(c) for c in ["white", "gray"]])[::-1]
    # Reduce isolated plate errors and points with excessive within-plate variability.
    mid = (z[1:-1] - z[:-2]) / (z[2:] - z[:-2])
    residual = np.zeros_like(y)
    residual[1:-1] = y[1:-1] - y[:-2] * (1 - mid[:, None]) - y[2:] * mid[:, None]
    quality = 1.0 / (1.0 + (cv / 0.12) ** 2 + (residual / np.array([0.11, 0.20])) ** 4)
    # Smooth a log-area trajectory on a 0.5 mm grid, with weak smoothing at short levels.
    xx = np.arange(np.floor(z.min()) - 1.0, np.ceil(z.max()) + 1.0, 0.5)
    kernel = np.exp(-0.5 * ((xx[:, None] - z[None, :]) / 4.0) ** 2)
    curve = (kernel @ (quality * y)) / (kernel @ quality)
    centres = []
    for level in SEGMENTS:
        row = next(r for r in rows if r["level"] == level)
        centres.extend(float(row["start_mm"]) - float(row["full_mm"]) * np.array([0.2, 0.5, 0.8]))
    # Marginalize over within-level position and 3 longitudinal scale hypotheses.
    query = np.asarray(centres)[:, None, None] + np.array([0.8, 1.0, 1.2])[None, :, None] * GRID
    out = []
    for k in range(2):
        t = np.interp(query, xx, curve[:, k])
        # Do not impose a hard boundary via atlas support. Continue the edge tangent
        # of the template with bounded magnitude, never the observed series.
        hi = np.clip((curve[-1, k] - curve[-17, k]) / 8.0, -0.025, 0.025)
        lo = np.clip((curve[16, k] - curve[0, k]) / 8.0, -0.025, 0.025)
        t += np.minimum(query - xx[0], 0) * lo + np.maximum(query - xx[-1], 0) * hi
        out.append(t.reshape(33 * 9, len(GRID)))
    return np.array(out)


def _sample(s, area, centres):
    """No extrapolation. Respect actual interval lengths, and skip unsupported gaps."""
    ok = np.isfinite(area) & (area > 0.0)
    target = centres[:, None] + GRID
    if ok.sum() < 2:
        return np.zeros_like(target), np.zeros_like(target)
    z = s[ok]
    v = np.log(area[ok])
    total = np.zeros_like(target)
    weight = np.zeros_like(target)
    for shift, w in [(-3.0, 1.0), (-1.5, 2.0), (0.0, 3.0), (1.5, 2.0), (3.0, 1.0)]:
        q = target + shift
        idx = np.clip(np.searchsorted(z, q), 1, len(z) - 1)
        gap = z[idx] - z[idx - 1]
        exact = np.minimum(abs(q - z[idx]), abs(q - z[idx - 1])) < 1.0e-8
        inside = (z[idx - 1] >= centres[:, None] - 30.0 - 1.0e-8) & (z[idx] <= centres[:, None] + 30.0 + 1.0e-8)
        good = ((q >= z[0]) & (q <= z[-1]) & (gap <= MAX_GAP + 1.0e-8) & inside) | exact
        good &= abs(GRID + shift) <= 30.0
        if shift == 0.0:
            valid = good
        total += w * np.interp(q, z, v) * good
        weight += w * good
    result = total / np.maximum(weight, 1.0)
    # A missing central sample cannot become available via smoothing.
    weight = np.where(valid, np.minimum(weight / 6.0, 1.0), 0.0)
    return result, weight


def _loss(x, w, t, sigma):
    # Fit an independent multiplicative scale per channel by centering log differences.
    a = w / np.maximum(w.sum(1, keepdims=True), 1.0e-12)
    loss = np.empty((len(x), len(t)))
    for lo in range(0, len(x), 80):
        q = slice(lo, lo + 80)
        d = x[q, None, :] - t[None, :, :]
        d -= (a[q, None, :] * d).sum(-1, keepdims=True)
        d /= sigma
        # Smooth L1 penalty for occasional distorted contours.
        loss[q] = ((2.0 * np.sqrt(1.0 + d * d) - 2.0) * a[q, None, :]).sum(-1)
    return loss


def _normalise(x):
    return x / x.sum(1, keepdims=True)


def _local(s, white, gray, centres):
    x, w = _sample(s, white, centres)
    mask = w > 0
    left = -np.min(np.where(mask, GRID, 0.0), axis=1)
    right = np.max(np.where(mask, GRID, 0.0), axis=1)
    width = left + right
    count = np.searchsorted(s, centres + 30.0, side="right") - np.searchsorted(s, centres - 30.0)
    supported = (width >= MIN_SPAN) & (count >= 4) & (mask.sum(1) >= 4)
    p = np.full((len(centres), 33), 1 / 33)
    confidence = np.zeros(len(centres))
    i = np.flatnonzero(supported)
    if not len(i):
        return p, supported, confidence
    templates = _templates()
    score = _loss(x[i], w[i], templates[0], SIGMA[0])
    if gray is not None:
        y, u = _sample(s, gray, centres[i])
        use = (u > 0).sum(1) >= 4
        influence = np.where(use, 0.75 * np.minimum(1.0, u.sum(1) / w[i].sum(1)), 0.0)[:, None]
        score = (score + influence * _loss(y, u, templates[1], SIGMA[1])) / (1.0 + influence)
    best = score.min(1)
    score -= best[:, None]
    marginal = np.exp(-np.minimum(2.4 * score, 45.0)).reshape(-1, 33, 9).mean(2)
    p[i] = _normalise(marginal)
    span = np.minimum(width[i] / 40.0, 1.0)
    balance = 0.55 + 0.45 * (2 * np.minimum(left[i], right[i]) / width[i])
    fill = np.minimum(1.0, (mask.sum(1)[i] - 1) * 4.5 / width[i])
    points = np.minimum(1.0, np.sqrt(count[i] / 9.0))
    confidence[i] = np.clip(span * balance * fill * points * np.exp(-0.25 * best), 0.0, 1.0)
    return p, supported, confidence


@lru_cache(maxsize=1)
def _by_point():
    return np.ascontiguousarray(_templates().transpose(0, 2, 1))


def _at_points(y, k, j, frac, wt):
    """Interpolate all templates at once, reusing the workspace on dense series."""
    curve = _by_point()[k]
    d = curve[j - 1]
    d *= (1.0 - frac)[:, None]
    other = curve[j]
    other *= frac[:, None]
    d += other
    np.subtract(np.log(y)[:, None], d, out=d)
    d /= SIGMA[k]
    np.multiply(d, wt[:, None], out=other)
    d -= other.sum(0)
    np.square(d, out=d)
    d += 1.0
    np.sqrt(d, out=d)
    d -= 1.0
    d *= 2.0 * wt[:, None]
    return d.sum(0)


def _centred(q, w, g):
    if len(q) < 3 or q[-1] - q[0] < MIN_SPAN:
        return np.full(33, 1.0 / 33), False, 0.0
    hs = np.diff(q)
    # Trapezoidal quadrature of the residual energy over observed distances.
    wt = np.r_[hs[0], hs[1:] + hs[:-1], hs[-1]] / (2.0 * (q[-1] - q[0]))
    j = np.clip(np.searchsorted(GRID, q), 1, len(GRID) - 1)
    frac = (q - GRID[j - 1]) / (GRID[j] - GRID[j - 1])
    neff = 1.0 / np.sum(wt * wt)
    # Both areas are validated before inference. Their sample locations coincide.
    loss = (_at_points(w, 0, j, frac, wt) + 0.75 * _at_points(g, 1, j, frac, wt)) / 1.75
    best = loss.min()
    likelihood = np.exp(-np.minimum(45.0, 2.4 * (loss - best))).reshape(33, 9).mean(1)
    width = q[-1] - q[0]
    balance = 0.55 + 0.45 * 2 * min(-q[0], q[-1]) / width
    reliability = min(1.0, width / 40.0) * balance * min(1.0, np.sqrt(neff / 9.0)) * min(1.0, MAX_GAP / np.diff(q).max()) * np.exp(-0.25 * best)
    return likelihood / likelihood.sum(), True, reliability


def local_profiles(x, white, gray):
    """Compare areas on a regular grid and directly at the observed coordinates.

    Input x increases caudally, whereas the tabulated abscissae increase rostrally.
    Neither estimator fills unmeasured gaps with a fixed number of slices.
    """
    return _profiles(*(np.asarray(a, dtype=np.float64).tobytes() for a in (x, white, gray)))


@lru_cache(maxsize=2)
def _profiles(distances: bytes, white_area: bytes, gray_area: bytes):
    """Reuse only local profiles when reopening an unchanged series."""
    x, white, gray = (np.frombuffer(a, dtype=np.float64) for a in (distances, white_area, gray_area))
    pos = -x[::-1]
    regular, _, weight = _local(pos, white[::-1], gray[::-1], -x)
    sparse = np.empty((len(x), 33))
    supported = np.empty(len(x), bool)
    confidence = np.empty(len(x))
    for i, centre in enumerate(-x):
        start, end = np.searchsorted(pos, centre - 30.0), np.searchsorted(pos, centre + 30.0, side="right")
        region = slice(start, end)
        sparse[i], supported[i], confidence[i] = _centred(pos[region] - centre, white[::-1][region], gray[::-1][region])
    result = regular, weight, sparse, supported, confidence
    for array in result:
        array.setflags(write=False)
    return result
