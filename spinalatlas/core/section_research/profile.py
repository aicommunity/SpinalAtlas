"""Version 3. Check weight peaks against independently scaled gray and cord shapes.

The previous contour path and its acceptance gate keep the original weights.
Only a supported disagreement can replace that path's segment. The shape
scores and their thresholds are empirical, not posterior probabilities.
"""

from __future__ import annotations

from functools import lru_cache

import cv2
import numpy as np
from scipy.spatial.distance import cdist
from scipy.special import softmax

from ..evidence import model
from . import contour, horn, ventral


def _fold(mask, scale):
    # The gray horns can stretch independently of the outer silhouette.
    # Remove translation and compensate for compression along each axis.
    m = cv2.moments(mask.astype(np.uint8), True)
    area = m["m00"]
    if min(area, m["mu20"], m["mu02"]) <= 0:
        raise ValueError("Degenerate cross section")
    x, y = m["m10"] / area, m["m01"] / area
    sx, sy = scale / np.sqrt(m["mu20"] / area), scale / np.sqrt(m["mu02"] / area)
    mat = np.float32([[sx, 0, 40 - sx * x], [0, sy, 40 - sy * y]])
    image = cv2.warpAffine(mask.astype(np.float32), mat, (81, 81))
    folded = 0.5 * (image[:, 40:] + image[:, 40::-1])
    return cv2.GaussianBlur(folded, (0, 0), 1.0)[::2, ::2].ravel()


def _describe(pairs):
    def unit(masks, scale):
        features = np.stack([_fold(m, scale) for m in masks])
        return features / np.maximum(np.linalg.norm(features, axis=1, keepdims=True), 1.0e-6)

    return unit(pairs[:, 0], 13), unit(pairs[:, 1], 16)


@lru_cache(maxsize=4)
def _library(holdout):
    # Reuse the validated bank and the same exclusion as the input profile.
    bank = model._bank(holdout)
    labels = bank.targets[model.ATLAS].argmax(1)
    if np.any(np.diff(labels) < 0):
        raise ValueError("Unsorted reference levels")
    starts = np.unique(labels, return_index=True)[1]
    return *_describe(bank.masks), starts


def distances(pairs, holdout=None):
    """Minimum distance per atlas level and to the other available animals."""
    gray, cord, starts = _library(holdout)
    x, y = _describe(pairs)
    d = cdist(x, gray) + 0.25 * cdist(y, cord)
    return np.minimum.reduceat(d[:, model.ATLAS], starts, axis=1), d[:, : -model.N_ATLAS].min(1)


def _upper(level):
    return (level >= 8) & (level <= 13)


def _lumbar(level):
    return (level >= 21) & (level <= 24)


def stabilize(base, learned, stable, features, scores, other):
    """Fuse the profile components without reading a filename or the primary map."""
    k, alt = base.argmax(1), learned.argmax(1)
    shape = scores.argmin(1)
    levels = np.arange(scores.shape[1])
    best = scores.min(1)
    gap = np.where(abs(levels - shape[:, None]) > 1, scores, np.inf).min(1) - best
    separation = np.where(horn.DEPT != horn.DEPT[shape, None], scores, np.inf).min(1) - best
    thoracic = (horn.DEPT[k] == 1) & (horn.DEPT[alt] == 1)
    # Downweight abrupt switches between distant modes. Avoid reinforcing
    # a caudal peak in a narrow section with a dorsally placed bridge.
    weight = learned.max(1)
    full = (abs(k - alt) <= 2) | ((horn.DEPT[k] == 2) & (horn.DEPT[alt] == 1))
    fraction = 0.5 * np.where(full, 1.0, np.clip((weight - 0.18) / 0.16, 0.0, 1.0))
    bridge = features[:, horn.NAMES.index("bridge_y")]
    aspect = features[:, horn.NAMES.index("aspect")]
    veto = (bridge < -0.20) & (aspect < 1.35) & (alt >= 15)
    consistent = np.where(thoracic, (weight > 0.3) & ~veto, abs(alt - stable) <= abs(k - stable))
    fraction = np.where(consistent, fraction, 0.0)[:, None]
    pooled = (1 - fraction) * base + fraction * learned

    # A distant lumbar-to-thoracic switch needs both relative and absolute
    # similarity, and a margin over every competing department.
    near = (abs(k - shape) <= 2) & (horn.DEPT[shape] == 1) & (best < 0.19) & (best < 0.85 * other)
    distant = _lumbar(k) & _upper(shape) & (separation > 0.045) & (best < 0.24) & (best < 0.95 * other)
    inside = (horn.DEPT[k] == 1) & (horn.DEPT[shape] == 1) & (gap > 0.04) & (best < 0.17) & (best < 0.8 * other)
    supported = distant | inside | near
    alpha = np.select([distant, inside, near], [0.9, 0.8, 0.55], default=0.0)[:, None]
    adjusted = (1 - alpha) * pooled + alpha * softmax(-scores / 0.02, axis=1)

    # In the absence of a close atlas match use the whole horn distribution
    # only when placement and relative height support the change of region.
    donor = horn._evaluate(features, horn._load())
    candidate = adjusted.argmax(1)
    height, width, location = features[:, :3].T
    upper = (
        (_lumbar(k) | _lumbar(candidate))
        & _upper(donor["level"])
        & (height > 0.44)
        & (width < 0.62)
        & (location < -0.07)
        & (features[:, horn.NAMES.index("h_dm")] > 0.65)
    )
    lower = _upper(candidate) & _lumbar(donor["level"]) & (height < 0.48) & (width < 0.60) & (best > 0.22)
    check = (upper | lower) & ~supported
    adjusted[check] = 0.2 * adjusted[check] + 0.8 * donor["profile"][check]
    return dict(adjusted=adjusted, shape=shape, supported=supported, gap=gap)


def decide(base, stable, features, weights):
    previous = ventral.decide(base, stable, features)
    peak = weights["adjusted"].argmax(1)
    separation = abs(previous["segment"] - peak)
    selected = weights["supported"] & ((separation >= 3) | ((separation > 1) & (weights["gap"] > 0.02)))
    segment = np.where(selected, peak, previous["segment"])
    return {
        **previous,
        **weights,
        "previous_segment": previous["segment"],
        "segment": segment,
        "selected": selected,
        "peak": peak,
        "alternative": np.where(previous["change"] == "keep", segment, previous["boundary"]),
        "mass": weights["adjusted"] @ np.eye(5)[horn.DEPT],
    }


def predict(pairs, base, learned, *, holdout=None, fixed=None):
    """For local sensitivity keep both the input and the adjusted profile fixed."""
    masks, base = contour.validate(pairs, base)
    _, learned = contour.validate(masks, learned)
    features = horn.features(masks)
    stable = contour.predict(masks, base)["call"]
    scores, other = distances(masks, holdout)
    weights = stabilize(base, learned, stable, features, scores, other)
    if fixed is not None:
        _, weights["adjusted"] = contour.validate(masks, fixed)
    return decide(base, stable, features, weights)
