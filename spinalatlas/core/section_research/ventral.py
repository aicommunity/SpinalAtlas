"""Advisory shape checks for contours with variable ventral horns.

The thresholds are empirical on related sections. Never use a corrected
level as a registration target. Codes follow segments.CAT (T1 = 8).
"""

from __future__ import annotations

import numpy as np

from . import contour, horn, stability


def correct(previous, donor, base, features):
    """Choose one check per row, retaining the version 1 call by default."""

    def column(name):
        return features[:, horn.NAMES.index(name)]

    peak = base.argmax(axis=1)
    aspect, moment = column("aspect"), column("outer_kurt")
    dorsal, edge, shoulder = column("hull_d0"), column("hull_v0"), column("hull_v1")
    depth, inner = column("h_d"), column("h_dm")
    spacing = column("d1")
    bridge, weight = column("bridge_y"), column("bridge_weight")
    height, width = column("height"), column("width")

    early = (previous >= 10) & (previous <= 15)
    late = (previous >= 16) & (previous <= 20)
    end = (previous >= 19) & (previous <= 20)
    # A short ventral span may resemble T9. Check dorsal spacing and the
    # gray bridge against the outer silhouette before using that match.
    close = late & (moment < 2.03) & (dorsal > 0.64) & (spacing < 0.29) & (bridge < -0.16) & (inner > 0.69) & (height > 0.425)
    broad = (
        late
        & (height > 0.44)
        & (spacing < 0.36)
        & (((edge > 0.745) & (depth > 0.88) & (bridge < -0.1)) | ((aspect > 1.38) & (weight < 0.11) & (inner > 0.68) & (edge > 0.73)))
    )
    thick = late & (moment < 2.01) & (weight > 0.12) & (dorsal > 0.64) & (edge < 0.75)
    # Also check the reverse direction and the two ends of the middle
    # thoracic band. Avoid pulling an ordinary T8 towards T5.
    caudal = (
        early & (peak >= 16) & (aspect > 1.38) & (weight < 0.115) & (edge < 0.73) & (((depth > 0.90) & (bridge > -0.23)) | ((edge < 0.71) & (moment > 2.06)))
    )
    compact = (
        (early | end)
        & (aspect < 1.38)
        & (edge < 0.715)
        & (moment > 2.03)
        & (depth < 0.9)
        & (weight > 0.105)
        & (spacing > 0.31)
        & (inner > 0.64)
        & (column("h_v") < 0.84)
        & (previous != 13)
    )
    middle = end & (aspect < 1.36) & (bridge < -0.22) & (edge > 0.71) & (depth < 0.92) & (shoulder < 0.95)
    narrow = (previous == 20) & (weight > 0.12) & (dorsal < 0.62) & (edge > 0.75) & (aspect < 1.38) & (spacing < 0.32)
    upper = early & (previous <= 11) & (bridge < -0.28) & (height < 0.46) & (dorsal > 0.645) & (aspect < 1.35) & (donor >= 15)
    # Round sections with a high fourth moment need both the peak and
    # the donor on the rostral side of the previous call.
    rounded = (
        (previous >= 15)
        & (previous <= 20)
        & (aspect < 1.15)
        & (moment > 2.10)
        & (peak >= 10)
        & (peak <= 15)
        & (donor >= 10)
        & (donor <= 14)
        & (previous - donor >= 3)
    )

    # Guard the department boundaries separately. Crossing between distant
    # enlargements also requires appreciable mass in the destination.
    cervical = (
        (previous >= 26)
        & (previous <= 27)
        & (width > 0.74)
        & (aspect > 1.38)
        & (column("location") > -0.16)
        & (column("skew") < -0.18)
        & (edge < 0.83)
        & (base[:, :8].sum(1) > 0.30)
    )
    lumbar = (
        (previous == 8)
        & (column("location") < -0.18)
        & (width > 0.62)
        & (edge > 0.85)
        & (bridge < -0.16)
        & (aspect < 1.38)
        & (column("waist") < 0.5)
        & (base[:, 21:28].sum(1) > 0.35)
    )
    junction = (previous >= 21) & (previous <= 23)
    lower = (
        junction
        & (width < 0.54)
        & (((height < 0.49) & (aspect > 1.4) & (inner < 0.64) & (edge < 0.72)) | ((previous == 23) & (aspect > 1.6) & (height < 0.47)))
    )
    thin = junction & (width < 0.47) & (height < 0.45) & (donor >= 16) & (donor <= 20)
    sacral = (previous >= 28) & (donor >= 21) & (donor < 28) & (abs(donor - previous) >= 3) & (width > 0.70) & (height > 0.55)
    transition = (previous <= 6) & (donor >= 8) & (donor <= 10) & (width < 0.60) & (base[:, 8:21].sum(1) >= 0.40)
    neck = (previous == 11) & (peak == 8) & (donor >= 8) & (donor <= 10)
    checks = [
        (transition, donor, "transition"),
        (sacral, donor, "sacral"),
        (neck, 8, "neck"),
        (lower, 20, "lower"),
        (thin, 19, "thin"),
        (lumbar, 26, "lumbar"),
        (cervical, np.where(donor == 7, 7, 6), "cervical"),
        (rounded, np.rint((2 * donor + peak) / 3).astype(int), "rounded"),
        (close, 12, "dorsal_spacing"),
        (broad, 12, "broad"),
        (thick, 14, "thick_bridge"),
        (caudal, 18, "caudal"),
        (compact, 16, "compact"),
        (middle, 15, "middle"),
        (narrow, 15, "narrow"),
        (upper, 13, "upper"),
    ]
    match, calls, names = zip(*checks)
    return np.select(match, calls, default=previous), np.select(match, names, default="")


def refine(candidate, donor, base, features):
    """Check for shifts in the opposite direction after a large contour change.

    Gates here are conditional on the first pass. Do not iterate corrections.
    """

    def column(name):
        return features[:, horn.NAMES.index(name)]

    peak = base.argmax(axis=1)
    width, waist = column("width"), column("waist")
    depth, inner = column("h_d"), column("h_dm")
    aspect, moment = column("aspect"), column("outer_kurt")
    dorsal, edge = column("hull_d0"), column("hull_v0")
    weight = column("bridge_weight")
    # A shift towards T4-T6 needs checking when the weight peak is caudal.
    early = (candidate >= 11) & (candidate <= 13) & (peak >= 16) & (peak <= 20)
    deep = early & (depth > 0.93) & (inner < 0.66) & (waist < 0.33)
    wide = early & (column("location") > -0.025) & (waist < 0.37) & (aspect > 1.3) & (column("v0") > 0.68)
    split = early & (width > 0.51) & (column("d0") > 0.44) & (edge < 0.74) & (column("skew") > -0.06) & (weight > 0.115)

    late = (candidate >= 17) & (candidate <= 20)
    slope = late & (weight > 0.115) & (moment < 2.01) & (dorsal > 0.66) & (edge < 0.75) & (inner > 0.66)
    slim = (candidate >= 21) & (candidate <= 23) & (depth > 1) & (width < 0.48) & (edge < 0.7) & (column("height") < 0.46)
    taper = (
        late & (candidate >= 19) & (depth < 0.86) & (weight > 0.11) & (width < 0.48) & (column("d1") > 0.29) & (edge < 0.705) & (inner > 0.66) & (aspect > 1.25)
    )
    # In a nearly round cord a shallow dorsal band can trigger contour's
    # tail rule. Shrink the two bounded estimates (T3-T9) towards T7.
    round_tail = (candidate == 19) & (peak >= 10) & (peak <= 17) & (width < 0.49) & (aspect < 1.25) & (depth < 0.95) & (moment > 2.05)
    middle = np.rint((np.clip(peak, 10, 16) + np.clip(donor, 10, 16) + 14) / 3).astype(int)
    tests = [deep, wide, split, slope, slim, taper, round_tail]
    return (
        np.select(tests, [18, 16, 16, 14, 19, 16, middle], default=candidate),
        np.select(tests, ["deep", "wide", "split", "slope", "slim", "taper", "round_tail"], default=""),
    )


def decide(base, stable, features):
    result = stability.decide(base, stable, features)
    before = result["segment"]
    candidate, first = correct(before, result["horn"], base, features)
    segment, second = refine(candidate, result["horn"], base, features)
    rule = np.where(segment == before, "", np.where(second != "", second, first))
    return {
        **result,
        "before": before,
        "segment": segment,
        "ventral_rule": rule,
        "alternative": np.where(result["change"] == "keep", segment, result["boundary"]),
    }


def predict(pairs, base):
    stable = contour.predict(pairs, base)["call"]
    return decide(np.asarray(base, float), stable, horn.features(pairs))
