"""Candidate matched estimates. Use the same functions on masks from any source."""

from functools import lru_cache

import numpy as np

from ..paths import resolve
from .shape import descriptors


@lru_cache(maxsize=1)
def reference():
    with np.load(resolve("pkg:section/donor.npz")) as z:
        return {name: z[name] for name in z.files}


def names():
    return list(reference()["names"])


@lru_cache(maxsize=3)
def anchors(metric):
    raw = reference()
    x = raw[metric + "_atlas"]
    k = raw["truth"]
    mu = np.array([np.median(x[k == j + 7], 0) for j in range(1, 14)])
    grad, off = np.polyfit(np.arange(3, 14), mu[2:], 1)
    return mu, grad, off


def axes(f, p, metric="l1"):
    n = names()
    mu, g, a = anchors(metric)

    def val(k):
        return f[:, n.index(k)]

    def mid(k, i, j):
        return np.median(mu[i - 1 : j, n.index(k)])

    def predict(k):
        j = n.index(k)
        return (val(k) - a[j]) / g[j]

    def dif(k, i, j):
        return (val(k) - mid(k, i, i)) / (mid(k, j, j) - mid(k, i, i))

    v = val("v2")
    ratio = val("d_v")
    # Compare ventral width with medians of both thoracic regions.
    up = mid("v2", 4, 7)
    lo = mid("v2", 10, 12)
    strength = (v - lo) / (up - lo)
    dv = dif("d_v", 9, 13)
    # Position inferred from multiple donor curves after contour normalization.
    h = predict("height")
    ht = predict("ht")
    mf = predict("m_frac")
    values = np.stack([h, ht, mf], 1)
    pos = (values.clip(2.0, 11.0)).mean(1)
    s = p[:, 10:21].sum(1)
    return dict(
        pos=pos,
        gm=values,
        h=h,
        ht=ht,
        mf=mf,
        ratio=ratio,
        spread=val("v_spread"),
        dv=dv,
        shift=val("shift"),
        skew=val("skew"),
        height=val("height"),
        middle=val("m_frac"),
        strength=strength,
        v=v,
        score=s,
        d=val("d_spread"),
        outer=val("aspect"),
        mv=val("m_v"),
    )


def choose(a, p, *, cut=0.70, rho=0.55, gate=0.50, margins=True):
    """Scores use zero-based level indices C1..Co2. All vectors are per observation."""
    k = p.argmax(1)
    # Intervene on concentrated T3-T13 support or a morphologically compatible shoulder.
    narrow = (a["ratio"] < 0.95) & (a["mv"] <= 0.70) & (a["spread"] < 0.35)
    hit = (a["score"] >= gate) | (narrow & (a["score"] >= 0.30))
    # Regress the three standardized measurements independently on the donor levels.
    # Limit the contribution of extrapolated positions and shrink towards the middle.
    early = 6.0 + rho * (a["pos"] - 6.0)
    # Near the T7/T8 transition, the centroid and asymmetry disagree with T4-T6.
    bridge = (a["skew"] > -0.05) & (a["shift"] < -0.02)
    early = np.minimum(8.0, np.where(bridge, np.maximum(7.0, early), early))
    early = np.where((a["shift"] >= 0.0) & (early >= 6.0), 9.0, early)
    early = np.where((k == 15) & (abs(early - 8.0) <= 1.0), 8.0, early)
    # Angular spread reopens in the lower thorax. A broad central section with
    # low skew and one with reversed skew imply different caudal support.
    late = 9.0 + np.clip(a["dv"] * 2.0, 0.0, 2.0)
    tail = (a["skew"] > -0.05) & (a["ratio"] > 0.70) & (a["mv"] > 0.61)
    if margins:
        tail = (a["skew"] > -0.05) & ((a["ratio"] > 0.70) | (a["mv"] > 0.63))
        early = np.where((a["shift"] >= -0.01) & (early >= 6.0) & (a["skew"] > -0.05), np.maximum(early, 8.0), early)
    late = np.where(tail, 12.0 + (a["height"] < 0.43), late)
    lower = ((a["strength"] < cut) & (a["spread"] < 0.31)) | tail
    tall = (a["height"] > 0.47) if margins else ((a["height"] > 0.47) & (a["spread"] > 0.30))
    centre = np.where(tall, 3.0, np.where(lower, late, early))
    if margins:
        # Keep predictions just beyond the end of the corrected range.
        hit &= ~(tall & (k <= 9))
        hit &= ~((k >= 20) & (centre >= 11) & (a["score"] < gate))
        hit &= ~((k == 20) & (centre >= 11))
    call = np.where(hit, np.rint(centre).astype(int) + 7, k)
    # A supported caudal peak can still be lost after a large ordinal correction.
    # Limit T10 -> T6-T8 to one level if both flanks and third moment agree.
    before = call.copy()
    edge = (k == 17) & (p[:, 18] > p[:, 16]) & (p[:, 19] > p[:, 15]) & (call >= 13) & (call <= 15) & (a["skew"] < -0.05)
    hold = (k == 17) & (call >= 19) & (p[:, 17] > 0.40)
    call = np.where(edge, 16, np.where(hold, k, call))
    return dict(
        call=call,
        before=before,
        limited=edge | hold,
        applied=hit,
        bridge=bridge & hit & ~lower & ~tall,
        tail=tail & hit & ~tall,
        position=centre + 7,
        score=a["score"],
        shift=a["shift"],
        amplitude=a["strength"],
        height=a["height"],
        ratio=a["ratio"],
        skew=a["skew"],
        disagree=abs(call - k) > 1,
    )


def validate(pairs, base):
    m = np.asarray(pairs)
    p = np.asarray(base)
    if m.ndim != 4 or m.shape[1:] != (2, 161, 161) or not len(m) or m.dtype != np.bool_:
        raise ValueError("Expected boolean [n,2,161,161] pairs (gray,whole), dorsal up")
    if p.shape != (len(m), 33) or p.dtype.kind not in "fiu" or not np.isfinite(p).all() or p.min() < 0:
        raise ValueError("Expected a finite nonnegative [n,33] profile")
    if not np.allclose(p.sum(1), 1.0, atol=1.0e-7, rtol=1.0e-6):
        raise ValueError("Expected normalized rows")
    if np.any(m[:, 0] & ~m[:, 1]) or np.any(m[:, 0].sum((1, 2)) < 20) or np.any((m[:, 1] & ~m[:, 0]).sum((1, 2)) < 20):
        raise ValueError("Expected nested, nonempty gray and whole masks")
    if np.any(m[:, 1, :, (0, -1)]) or np.any(m[:, 1, (0, -1), :]):
        raise ValueError("Clipped or nonstandard outer mask")
    return m, p.astype(float)


def predict(pairs, base):
    m, p = validate(pairs, base)
    with np.errstate(divide="raise", invalid="raise", over="raise"):
        f, names = descriptors(m)
        if not np.isfinite(f).all():
            raise ValueError("Degenerate sections")
        a = axes(f, p)
        return choose(a, p)
