"""Regional hypotheses using one pair of masks, dorsal side up."""

import numpy as np

from . import horn

DEPT = horn.DEPT


def conditional(p, start, end, default):
    """Ordinal conditional mean. A zero-mass group cannot define a mean."""
    a = p[:, start:end]
    w = a.sum(1)
    return np.divide(a @ np.arange(start, end, dtype=float), w, out=np.asarray(default, float).copy(), where=w > 1.0e-12)


def choose(p, stable, h, donor, *, delta=0.0):
    """Array interface for replay and sensitivity. No rows are pooled."""
    c = stable.copy()
    d = donor["region"]
    level = donor["level"]
    raw = DEPT[stable]
    mass = p @ np.eye(5)[DEPT]
    height, width, location, bridge, skew = h[:, 0], h[:, 1], h[:, 2], h[:, 6], h[:, 25]
    # The donor sometimes confuses C7 with the lumbar enlargement.
    # Require additional anatomical support for each direction.
    neck = (stable >= 8) & (d == 0) & ((location > delta) | (skew < -0.35 - delta)) & (abs(stable - level) > 1)
    upper = stable <= 10
    broad = (width > 0.625 + delta) & (location < -0.18 - delta)
    dorsal_wide = h[:, 8] - h[:, 12] > delta
    low_bridge = (bridge < -0.20 - delta) & (skew > -0.15 + delta) & (mass[:, 2] > 0.10 + delta)
    lumbar = upper & broad & (((d == 2) & dorsal_wide) | low_bridge)
    # A thin cord profile near the thoracolumbar junction is a separate case.
    junction = upper & (d == 2) & (height < 0.46 - delta) & (width < 0.60 - delta) & (mass[:, 2] > 0.1 + delta)
    thorax = (raw == 2) & (d == 1) & (level <= 10) & (height > 0.50 + delta) & (width < 0.62 - delta) & (p[:, 8:11].sum(1) > 0.1 + delta)
    if np.max(neck.astype(int) + lumbar + junction + thorax) > 1:
        raise ValueError("overlapping regional hypothesis rules")
    mu = conditional(p, 0, 8, level)
    c[neck] = np.rint((2 * level[neck] + mu[neck]) / 3).astype(int)
    # The independent atlas can mistake a broad L6 for T2. Use the original
    # lumbar subprofile for level, never the thoracic peak of that atlas.
    mu = conditional(p, 21, 28, np.clip(level, 21, 27))
    c[lumbar] = np.rint(mu[lumbar]).astype(int)
    # Unstable C vs lower thorax. Choose within T12..L2 using caudal support.
    mu = conditional(p, 19, 23, np.clip(level, 19, 22))
    c[junction] = np.rint(mu[junction]).astype(int)
    mu = conditional(p, 8, 11, np.clip(level, 8, 10))
    c[thorax] = np.rint(mu[thorax]).astype(int)
    rule = np.select([neck, lumbar, junction, thorax], ["cervical", "lumbar", "junction", "upper_T"], default="keep")
    # This gate measures signs of a *distant* disagreement only. Existing
    # segmentation QC and local contour warnings are never superseded.
    far = (raw != d) & (abs(level - stable) >= 10)
    potential = ((raw == 0) & (mass[:, 2] >= 0.40)) | ((raw == 2) & (mass[:, 0] >= 0.40))
    flag = far | potential | (c != stable)
    reason = np.where(rule != "keep", rule, np.where(far, "distant_shapes", np.where(potential, "rival_mass", "")))
    return dict(
        call=c,
        stable=stable,
        flag=flag,
        reason=reason,
        rule=rule,
        horn=level,
        region=DEPT[c],
        far=far,
        rival=potential,
        location=location,
        bridge=bridge,
        height=height,
        width=width,
        skew=skew,
        mass=mass,
        horn_mass=donor["prob"],
    )


def threshold():
    ref = horn._load()
    t = ref["target"]
    sk = ref["mean"][:, horn.NAMES.index("outer_skew")]
    top = np.median(sk[(t >= 8) & (t <= 10)])  # T1..3
    bottom = np.median(sk[(t >= 25) & (t <= 27)])  # L5..7
    if not bottom < top:
        raise ValueError("Incompatible donor")
    return (top + bottom) / 2


def apply(v1, h, *, offset=0.0, limit=2 / 3):
    """Check independent support for the low-bridge exception."""
    # When the donor does not favor L, low placement alone is not enough.
    # Require a compatible outer silhouette and no dominant thoracic score.
    sky = h[:, horn.NAMES.index("outer_skew")]
    exceptional = (v1["rule"] == "lumbar") & (DEPT[v1["horn"]] != 2)
    boundary = sky >= threshold() + offset
    dominant = v1["mass"][:, 1] >= limit
    veto = exceptional & (boundary | dominant)
    safe = np.where(veto, v1["stable"], v1["call"])
    return dict(
        **v1,
        safe=safe,
        review=v1["flag"] | veto,
        action=np.where(veto, "lumbar_veto", v1["reason"]),
        veto=veto,
        by_outer=exceptional & boundary,
        by_mass=exceptional & dominant,
        outer_skew=sky,
        safe_region=DEPT[safe],
    )


def decide(p, stable, h, **kwargs):
    donor = horn._evaluate(h, horn._load())
    return apply(choose(p, stable, h, donor), h, **kwargs)


def propose(o, p):
    x = o["safe"]
    d = o["horn"]
    b = np.argmax(p, axis=1)
    w = o["width"]
    h = o["height"]
    cervical = (x <= 6) & (d >= 8) & (d <= 10) & (w < 0.60) & (o["mass"][:, 1] >= 0.4)
    shoulder = (x >= 11) & (x <= 12) & (b == 8) & (d >= 8) & (d <= 10)
    sacrum = (x >= 28) & (DEPT[d] == 2) & (abs(x - d) >= 3)
    small = (x >= 22) & (x <= 23) & (w < 0.54) & (h < 0.50)
    transition = small & (DEPT[d] == 1) & (o["skew"] < 0)
    # A geographically distant dorsal atlas match is used for direction only.
    beyond = transition & ((x == 23) | (w < 0.475))
    out = x.copy()
    out[cervical | sacrum] = d[cervical | sacrum]
    out[shoulder] = b[shoulder]
    out[small] = 22
    out[transition] = 21
    out[beyond] = 20
    key = np.select(
        [cervical, shoulder, sacrum, beyond, transition, small & (x == 23)], ["upper_T", "shoulder", "lumbar", "last_T", "first_L", "second_L"], default="keep"
    )
    return dict(boundary=out, change=key, inspect=(out != x) | o["review"])
