"""Second pass on the thoracic shape hypotheses.

These empirical safeguards were developed on deformations of known subjects.
They are advisory. Section identity, ground truth and series order are never
available here. All level codes are zero based (T1 = 8).
"""

from __future__ import annotations

import numpy as np

from . import contour, horn, thoracic


def decide(base, stable, features):
    result = thoracic.decide(base, stable, features)
    first, safe = result["segment"], result["safe"]
    donor, peak = result["horn"], np.argmax(base, axis=1)

    def column(name):
        return features[:, horn.NAMES.index(name)]

    depth, bridge = column("h_d"), column("bridge_y")
    mid, ventral, edge = column("hull_m"), column("hull_v1"), column("hull_v0")
    # A bent outer silhouette alone may move a good T6/T7 match to T10.
    # Require supporting gray shape if the dorsal band is short.
    veto = (result["thoracic"] == "caudal") & (depth < 0.90) & ((bridge < -0.25) | (column("v0") > 0.66))
    unchanged = first == safe
    # Allow a wider ventral edge only with a deep dorsal band and a
    # pronounced fourth moment of the outer vertical mass distribution.
    deep = (
        unchanged
        & (safe >= 11)
        & (safe <= 14)
        & (mid + ventral > 1.94)
        & (depth > 0.94)
        & (edge < 0.755)
        & (column("height") < 0.45)
        & (column("outer_kurt") > 2.04)
        & (bridge > -0.24)
    )
    # A broad gray silhouette with a dorsally placed bridge can match T4
    # under a pinched contour. Limit both middle shifts to three levels.
    middle = unchanged & (safe == 11) & (mid < 0.985) & (edge < 0.73) & (column("width") >= 0.50) & (depth > 0.91) & (bridge < -0.24)
    concordant = unchanged & (safe == 10) & (abs(peak - donor) <= 1) & (donor >= 13) & (donor <= 15) & (peak >= 13) & (peak <= 15)
    conditions = [veto, deep, middle, concordant]
    segment = np.select(conditions, [safe, 17, 14, 13], default=first)
    reason = np.select(conditions, ["", "deep", "middle", "agreement"], default=result["thoracic"])
    return {
        **result,
        "segment": segment,
        "alternative": np.where(result["change"] == "keep", segment, result["boundary"]),
        "thoracic": reason,
        "thoracic_veto": veto,
    }


def predict(pairs, base):
    stable = contour.predict(pairs, base)["call"]
    return decide(np.asarray(base, float), stable, horn.features(pairs))
