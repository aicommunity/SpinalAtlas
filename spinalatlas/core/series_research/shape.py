"""Two morphology profiles used only in the experimental sequence model.

These are deliberately separate from the current single-section corrections.
Indexing is zero based, C1 through Co2. All positions are in one mask frame.
"""

from functools import lru_cache

import numpy as np

from ..paths import RESOURCES

MID = np.arange(11, 15)  # T4 .. T7
LOW = np.arange(16, 20)  # T9 .. T12
X = np.arange(161, dtype=float) + 0.5


@lru_cache(maxsize=2)
def _features(name: str) -> np.ndarray:
    with np.load(RESOURCES / "sequence" / name, allow_pickle=False) as data:
        features = data["features"]
    expected = (8, 2, 4 if name == "atlas.npz" else 12)
    if features.shape != expected or not np.isfinite(features).all():
        raise ValueError("Повреждены эталонные признаки серии")
    features.setflags(write=False)
    return features


def _interval(weights, tail=0.01):
    """Treat mass as uniform within a pixel when interpolating quantiles."""
    c = weights.cumsum()
    q = c[-1] * np.array([tail, 1 - tail])
    j = np.searchsorted(c, q)
    return j + 1 - (c[j] - q) / weights[j]


def _measure(pair):
    gray, cord = pair.astype(float, copy=False)
    a, b = _interval(cord.sum(0))
    c, d = _interval(cord.sum(1))
    u, w = _interval(gray.sum(0))
    t, z = _interval(gray.sum(1))

    def band(lo, hi):
        weights = np.clip(np.minimum(X + 0.5, t + hi * (z - t)) - np.maximum(X - 0.5, t + lo * (z - t)), 0.0, 1.0)
        s = weights @ gray
        if s.sum() <= 0:
            raise ValueError("Нет серого вещества в полосе измерения")
        left, right = _interval(s, 0.05)
        return (right - left) / (b - a), 2 * abs(X - 0.5 * (u + w)) @ s / (s.sum() * (b - a))

    dorsal, offset = band(0.05, 0.35)
    middle, _ = band(0.35, 0.65)
    ventral, v = band(0.65, 0.95)
    fill = gray.sum() / ((w - u) * (z - t))
    aspect = (b - a) / (d - c)
    return np.array(
        [
            v,
            fill,
            aspect,
            v * fill,
            v * 2 * middle / (dorsal + ventral),
            v / aspect,
            (t - c) / (d - c),
            dorsal,
            offset,
            gray.sum() / cord.sum(),
            ventral,
            middle,
        ]
    )


def _initial(f, p):
    donor = _features("atlas.npz")
    levels = np.median(donor[:, :, 0] * donor[:, :, 1], axis=1)
    upper, lower = np.median(levels[:4]), np.median(levels[4:])
    if p.argmax() not in LOW or f[3] <= (upper + lower) / 2:
        return p
    logits = -0.5 * ((f[3] - levels[:4]) / ((upper - lower) / 4)) ** 2
    vote = np.exp(logits - logits.max())
    out = 0.25 * p
    out[MID] += 0.75 * vote / vote.sum()
    return out


def _local(f, a, cols):
    """Scale differences by inter-level variation or donor tracing differences."""
    c = np.median(a, axis=1)[:, cols]
    sigma = np.maximum(np.ptp(c, axis=0) / 3, np.median(abs(a[:, 0, cols] - a[:, 1, cols]), axis=0))
    dist = (((f[cols] - c) / np.maximum(sigma, 1e-8)) ** 2).mean(-1)
    w = np.exp(-0.5 * (dist - dist.min()))
    return w / w.sum()


def _alternative(f, p):
    atlas = _features("secondary.npz")
    med = np.median(atlas, axis=1)
    early, late = np.median(med[:4], axis=0), np.median(med[4:], axis=0)
    signs = (f - (early + late) / 2) / (early - late)
    # Restrict movement between the two thoracic windows to supported peaks.
    initial = p.argmax()
    if initial in LOW and signs[3] > 0 and signs[4] > 0.25 and signs[6] > 0:
        local = _local(f, atlas[:4], [7, 8])
        prior = (p[MID] + 1.0e-12) / (p[MID].sum() + 4.0e-12)
        avg = (0.5 * (prior + local)) @ MID
        out = 0.25 * p
        out[MID] += 0.75 * np.maximum(1.0 - abs(MID - avg), 0.0)
        return out
    if initial in MID and signs[5] <= 0 and p[LOW].sum() > 0.01:
        out = 0.25 * p
        out[LOW] += 0.75 * (p[LOW] / p[LOW].sum())
        return out
    if initial in LOW and f[0] <= med[4:, 0].max():
        q = _local(f, atlas[4:], [9])
        if abs(initial - LOW[q.argmax()]) >= 2:
            out = 0.25 * p
            out[LOW] += 0.75 * q
            return out
    return p


def profiles(pair, base):
    f = _measure(pair)
    return _initial(f, base), _alternative(f, base)
