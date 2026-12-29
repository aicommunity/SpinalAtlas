"""Experimental advisory for upside-down transverse sections. No automatic flipping."""

import numpy as np

from . import horn


def _measure(h):
    levels = horn._load()
    scale = np.mean(levels["mean"][:, horn.NAMES.index("hull_v0")] - levels["mean"][:, horn.NAMES.index("hull_d0")])
    if not scale > 0:
        raise ValueError("Expected dorsal-up atlas")
    d = horn._evaluate(h, levels)["distance"]
    edge = h[:, horn.NAMES.index("hull_d0")] - h[:, horn.NAMES.index("hull_v0")]
    return d, edge / scale


def inspect(pairs):
    """Return scores for valid nested boolean masks [n,2,161,161] (gray, whole)."""
    h = horn.features(pairs)
    d, edge = _measure(h)
    g = horn.features(np.asarray(pairs)[:, :, ::-1, :])
    e, _ = _measure(g)
    log_ratio = np.log(np.maximum(d, 1.0e-12)) - np.log(np.maximum(e, 1.0e-12))
    score = log_ratio + 3.0 * edge
    return dict(alert=score > np.log(2.0), score=score, direct=d, flipped=e, log_ratio=log_ratio, edge=edge, outer_skew=h[:, horn.NAMES.index("outer_skew")])


def alert(pairs):
    """Boolean [n]. True requests manual review of orientation before prediction."""
    return inspect(pairs)["alert"]
