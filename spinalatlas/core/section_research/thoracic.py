"""Experimental corrections inside the thoracic region only.

Thresholds selected on historical contour perturbations. Repeated surfaces and
positions of one animal cannot establish accuracy on an unseen animal. An
individual correction always carries a request to review the two hypotheses.
"""

from __future__ import annotations

import numpy as np

from . import contour, horn, regional


def correct(level: np.ndarray, features: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Only dorsal-up, complete sections. No changes to levels outside T3..T13."""

    def measure(name: str) -> np.ndarray:
        return features[:, horn.NAMES.index(name)]

    height, width = measure("height"), measure("width")
    location, bridge = measure("location"), measure("bridge_y")
    aspect, kurt = measure("aspect"), measure("outer_kurt")
    middle, ventral, edge = measure("hull_m"), measure("hull_v1"), measure("hull_v0")
    depth = measure("h_d")
    # The five bands each contain one fifth of the whole section. The middle
    # and ventral breadths help distinguish similar gray horns at T6 and T10.
    broad = (middle + ventral > 1.94) & (kurt > 2.01) & (edge < 0.745) & (height < 0.45)
    deep = (depth > 0.94) | ((ventral > 0.95) & (depth > 0.87))
    lower = broad & (deep | (ventral > 0.955)) & ((bridge > -0.24) | (ventral > 0.955))
    narrow = (kurt > 2.025) & (width < 0.475) & (edge < 0.725) & (bridge > -0.24)
    # A tall standardized gray shape can be assigned T3. Check raw aspect
    # and the sign of the dorsal-ventral third moment before accepting it.
    tail = (level == 10) & (height < 0.51) & (measure("skew") > 0) & (aspect > 1.45)
    thin = (level == 10) & (height < 0.48) & (width < 0.48) & (kurt > 2.015) & (middle > 0.985) & (bridge > -0.24)
    early = (level >= 11) & (level <= 14)
    late = (level >= 16) & (level <= 20)
    caudal = early & (lower | narrow)
    displaced = early & (location > -0.025) & (measure("outer_skew") < -0.07)
    high = late & (measure("top") < -0.92) & (edge > 0.74) & (kurt < 2.02)
    slim = late & (bridge < -0.22) & (measure("d1") < 0.295) & (kurt < 2.015)
    central = late & (level >= 19) & (height < 0.455) & (bridge < -0.22) & (aspect < 1.38) & ((measure("v1") > 0.51) | (kurt < 2.015))
    # Specific corrections take precedence. Indices are zero based, T1=8.
    conditions = [central, slim, high, displaced, caudal, thin, tail]
    corrected = np.select(conditions, [15, 13, 11, 16, 17, 17, 19], default=level)
    reasons = np.select(conditions, ["central", "slim", "high", "displaced", "caudal", "thin", "tail"], default="")
    return corrected, reasons


def decide(base, stable, features):
    """Combine the old thoracic estimate, regional safeguards and boundary alternative."""
    state = regional.decide(base, stable, features)
    edge = regional.propose(state, base)
    result, reason = correct(state["safe"], features)
    other = np.where(edge["change"] == "keep", result, edge["boundary"])
    return {**state, **edge, "segment": result, "alternative": other, "thoracic": reason}


def predict(pairs, base):
    """Evaluate every section independently, before the orientation and acceptance gates."""
    stable = contour.predict(pairs, base)["call"]
    return decide(np.asarray(base, float), stable, horn.features(pairs))
