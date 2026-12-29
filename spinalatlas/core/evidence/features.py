"""Признаки одного поперечного среза. Порядок строк не участвует в расчёте."""
from __future__ import annotations

import cv2
import numpy as np
from scipy.ndimage import gaussian_filter
from scipy.special import logit

from .. import level

MID = 80
SIDE = 2 * MID + 1
SCALE = 92  # корень из площади всего среза в нормированном кадре


def normalize(gray: np.ndarray, cord: np.ndarray) -> tuple[np.ndarray, float]:
    """Маски уже выпрямлены вокруг канала. Оба слоя переносятся в один и тот же кадр."""
    gray, cord = np.asarray(gray) > 0, np.asarray(cord) > 0
    if gray.ndim != 2 or gray.shape != cord.shape or not gray.any() or np.any(gray & ~cord) or not np.any(cord & ~gray):
        raise ValueError("Нужны вложенные маски серого вещества и всего среза")
    y, x = np.nonzero(cord)
    if len(x) < 3:
        raise ValueError("Недостаточная площадь среза")
    small, large = np.linalg.eigvalsh(np.cov([x, y], bias=True))
    if small <= 0 or not np.isfinite(large):
        raise ValueError("Нельзя измерить отношение осей среза")
    scale = SCALE / np.sqrt(len(x))
    m = np.array([[scale, 0, MID - scale * x.mean()], [0, scale, MID - scale * y.mean()]])
    pair = np.stack([cv2.warpAffine(a.astype(np.uint8), m, (SIDE, SIDE), flags=cv2.INTER_NEAREST) > 0 for a in (gray, cord)])
    if not pair[0].any() or np.any(pair[1, [0, -1]]) or np.any(pair[1, :, [0, -1]]):
        raise ValueError("Срез не помещается в нормированный кадр")
    return pair, float(np.sqrt(large / small))


def _quantiles(hist: np.ndarray, quantiles) -> np.ndarray:
    cumulative = hist.cumsum(-1) / hist.sum(-1, keepdims=True)
    return np.stack([(cumulative < f).sum(-1) for f in quantiles], axis=-1)


def _unit(a: np.ndarray) -> np.ndarray:
    flat = a.reshape(len(a), -1)
    return flat / np.maximum(np.linalg.norm(flat, axis=1, keepdims=True), 1e-10)


def _half_shapes(halves: np.ndarray) -> dict[str, np.ndarray]:
    """Сравнимые ширины и положения рогов по двум половинам с общим положением канала."""
    x = halves.astype(float)
    rows = x.sum(3)
    ys = _quantiles(rows, np.linspace(0.015, 0.985, 17))
    xs = _quantiles(x.sum(2), np.linspace(0.015, 0.985, 11))
    height = np.maximum(ys[:, :, -1:] - ys[:, :, :1], 2)
    width = np.maximum(xs[:, :, -1:] - xs[:, :, :1], 2)
    median = ys[:, :, 8:9]
    distance = level.CX - np.arange(level.W)
    y = (np.arange(level.H) - median) / height
    area = rows.sum(-1)

    def profile(values, sigma):
        kernel = (np.exp(-0.5 * ((y - t) / sigma) ** 2) for t in np.linspace(-0.75, 0.75, 17))
        return np.stack([(k * values).sum(-1) / area for k in kernel], -1).mean(1)

    features = {
        "width": profile(rows, 0.065),
        "curve": profile((x * distance).sum(3), 0.07),
        "quant": np.concatenate([(ys - median) / height, (xs - level.CX) / width], -1).mean(1),
        "size": np.log(np.concatenate([height, width], -1)).mean(1),
    }
    mean = halves.mean(axis=1).astype(np.float32)
    center = (mean.sum(2) @ np.arange(level.H)) / mean.sum((1, 2))
    aligned = np.stack([
        cv2.warpAffine(a, np.float32([[1, 0, 0], [0, 1, level.CY - v]]), (level.W, level.H))
        for a, v in zip(mean, center)
    ])
    for std in (1.8, 4.0):
        features[f"blur{int(std)}"] = _unit(gaussian_filter(aligned, (0, std, std))[:, ::3, ::3])
    return features


def _spatial(masks: np.ndarray) -> dict[str, np.ndarray]:
    """Положение серого относительно целого сечения и его форма с поправкой на сжатие."""
    gray, cord = masks.transpose(1, 0, 2, 3).astype(np.float32)
    yy, xx = np.mgrid[-MID:MID+1, -MID:MID+1] / SCALE

    def moment(v, k):
        return (v * k).sum((1, 2)) / v.sum((1, 2))

    def fold(v):
        return 0.5 * (v[:, :, MID:] + v[:, :, MID::-1])

    def image(a):
        return _unit(gaussian_filter(a, (0, 3, 3))[:, ::4, ::4])

    nx = np.sqrt(moment(cord, xx**2))
    ny = np.sqrt(moment(cord, yy**2))
    if np.any(nx <= 0) or np.any(ny <= 0):
        raise ValueError("Вырожденная маска среза")
    half = fold(gray)
    quantiles = (0.025, 0.10, 0.25, 0.50, 0.75, 0.90, 0.975)
    y = _quantiles(half.sum(2), quantiles) - MID
    x = _quantiles(half.sum(1), quantiles)
    ix = np.clip(np.rint(np.arange(MID+1) * nx[:, None] * 4), 0, MID).astype(int)
    iy = np.clip(np.rint(np.arange(-MID, MID+1) * ny[:, None] * 4) + MID, 0, 2 * MID).astype(int)
    stretched = half[np.arange(len(half))[:, None, None], iy[:, :, None], ix[:, None, :]]
    return {
        "relative": np.c_[y / ny[:, None], x / nx[:, None]] / SCALE,
        "location": np.c_[moment(gray, yy) / ny, np.sqrt(moment(gray, xx**2)) / nx, np.sqrt(moment(gray, yy**2)) / ny],
        "whole": image(half),
        "whitened": image(stretched),
        "cord": image(fold(cord)),
    }


def describe(halves: np.ndarray, fraction: np.ndarray, ratio: np.ndarray, masks: np.ndarray) -> dict[str, np.ndarray]:
    """Ни масштаб, ни положение среза вдоль оси мозга в признаки не входят."""
    return _half_shapes(halves) | _spatial(masks) | {"frac": logit(fraction[:, None]), "axis": np.log(ratio[:, None])}
