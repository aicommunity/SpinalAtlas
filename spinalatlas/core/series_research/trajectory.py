"""Monotone hypotheses for an ordered fragment with unknown origin and length scale."""

from functools import lru_cache

import numpy as np

from ..segments import CAT
from .local import local_profiles, reference

K = np.arange(len(CAT))


def norm(a):
    return a / a.sum(-1, keepdims=True)


def soft(x):
    return norm(np.exp(x - x.max(-1, keepdims=True)))


@lru_cache(maxsize=1)
def _curves():
    rows = reference()
    lengths = np.array([next(float(r["full_mm"]) for r in rows if r["level"] == level) for level in CAT])
    edges = np.r_[0.0, lengths.cumsum()]
    levels = np.array([CAT.index(r["level"]) for r in rows])
    curves = []
    for channel in ("white", "gray"):
        values = np.log([float(r[channel]) for r in rows])
        curves.append(np.array([np.median(values[levels == i]) for i in K]))
    return edges, (edges[:-1] + edges[1:]) * 0.5, curves


def _registered(profiles, x, white, gray):
    """Marginalize the same candidate shifts and speeds for all three models."""
    edges, centers, curves = _curves()
    span, n = x[-1], len(x)
    if n < 3 or span < 6:
        return profiles, False
    starts, speeds = [], []
    for sc in np.linspace(0.70, 1.30, 13):
        residual = edges[-1] - sc * span
        if residual < -4:
            continue
        shifts = np.arange(-2.0, residual + 2.01, 2.0)
        speeds.extend([sc] * len(shifts))
        starts.extend(shifts)
    if not starts:
        return profiles, False
    starts, speeds = np.array(starts), np.array(speeds)

    # Integrate over measured distance, with capped weights for large gaps.
    gaps = np.minimum(5.0, np.diff(x))
    weights = norm(np.r_[gaps, 0.0] + np.r_[0.0, gaps])
    smooth = norm(np.exp(-0.5 * (K[:, None] - K) ** 2))
    ll = np.log(np.maximum(profiles @ smooth, 1.0e-6))
    ll = np.maximum(ll - ll.max(-1, keepdims=True), -5.0)
    evidence = np.empty((len(profiles), len(starts)))
    # Bound temporary matrix sizes for long series. Ordinals fit in one byte.
    levels = np.empty((len(starts), n), dtype=np.uint8)
    block = max(1, 250_000 // n)
    for begin in range(0, len(starts), block):
        part = slice(begin, begin + block)
        query = starts[part, None] + speeds[part, None] * x
        levels[part] = np.searchsorted(edges[1:-1], query)
        for i, channel in enumerate(ll):
            evidence[i, part] = np.sum(channel[np.arange(n), levels[part]] * weights, axis=1)
        for v, ref, sigma, mix in [(white, curves[0], 0.065, 0.8), (gray, curves[1], 0.14, 0.55)]:
            # Remove independent common multiplicative factors in log space.
            u = np.log(v)[None, :] - np.interp(query, centers, ref)
            u -= (u @ weights)[:, None]
            evidence[:, part] -= mix * ((np.sqrt(1 + (u / sigma) ** 2) - 1) @ weights)
    eff = min(26.0, max(2.0, span / 7.0), n / 2.0)
    votes = soft(evidence * eff - 0.5 * (np.log(speeds) / 0.14) ** 2)
    marg = np.array([[np.bincount(j, weights=vote, minlength=len(CAT)) for j in levels.T] for vote in votes])
    return marg, True


def _monotone(emit, x):
    """Non-decreasing traceback with a mild gap-dependent cost, no fixed endpoints."""
    logp = np.log(np.maximum(emit, 1.0e-12))
    dp = logp[0].copy()
    prev = np.zeros((len(x), len(CAT)), dtype=np.int16)
    delta = K[None, :] - K[:, None]
    for j, gap in enumerate(np.diff(x), start=1):
        penalty = np.where(delta < 0, np.inf, 1.8 * np.maximum(0.0, delta - max(1.0, gap / 6.0)) ** 2)
        v = dp[:, None] - penalty
        prev[j] = v.argmax(0)
        dp = logp[j] + v.max(0)
    ans = np.empty(len(x), dtype=int)
    ans[-1] = dp.argmax()
    for j in range(len(x) - 1, 0, -1):
        ans[j - 1] = prev[j, ans[j]]
    return ans


def solve(x, white, gray, base, initial, alternative, learned):
    """Prepared rows are in head-to-tail order. Coordinates start at zero."""
    local, weight, sparse, support, confidence = local_profiles(x, white, gray)
    local_ev = np.maximum(np.log(local.clip(1e-14)) - np.log(local.max(1, keepdims=True)), -5.0)
    primary = soft(np.log((0.65 * base + 0.35 * initial).clip(1.0e-12)) + 0.8 * weight[:, None] * local_ev)

    frac = np.clip(2 * confidence, 0, 0.8)[:, None]
    morph = [0.25 * base + 0.75 * alternative, 0.15 * base + 0.50 * alternative + 0.35 * learned]
    inputs = np.stack([primary, *(norm((1 - frac) * q + frac * sparse) for q in morph)])
    registered, ok = _registered(inputs, x, white, gray)
    span = x[-1]
    strength = np.clip((span - 6) / 22, 0, 1) * np.clip((len(x) - 2) / 4, 0, 1) if ok else 0.0
    score = soft(0.55 * np.log(primary.clip(1.0e-12)) + 1.35 * strength * np.log(registered[0].clip(2.0e-4)))
    series = _monotone(score, x)
    strength = np.clip((span - 6) / 26, 0, 1) * min(1.0, (len(x) - 1) / 5) if ok else 0.0
    long = np.clip((span - 30.0) / 60.0, 0, 1)
    logits = np.log(inputs[1:].clip(1e-10)) * (1 - 0.5 * long)
    logits += strength * (0.55 + 0.90 * long) * np.log(registered[1:].clip(3e-4))
    direct, multi = (_monotone(soft(q), x) for q in logits)

    uncertain = (~support) | (confidence < 0.20) | (abs(registered[2].argmax(1) - multi) > 1) | (abs(sparse.argmax(1) - multi) > 1)
    bad = np.diff(x) > 8.0
    uncertain[:-1] |= bad
    uncertain[1:] |= bad
    if not ok:
        uncertain[:] = True
    return series, direct, multi, support, uncertain
