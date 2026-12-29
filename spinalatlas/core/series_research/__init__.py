"""Additional hypotheses for partial myelin series from one adult cat.

The normal map, accepted conclusions and order-only path are never used as labels.
Each usable section supplies its own morphology scores and physical tissue areas.
"""

from __future__ import annotations

import math

import numpy as np

from ..segments import CAT
from .shape import profiles
from .trajectory import solve

VERSION = 1


def _positive(value) -> float:
    if isinstance(value, (bool, str)) or not isinstance(value, (int, float, np.number)) or not math.isfinite(value) or value <= 0:
        raise ValueError("Для серии нужны положительные площади и масштаб")
    return float(value)


def _profile(data) -> np.ndarray:
    value = np.asarray(data)
    if value.shape == (1, len(CAT)):
        value = value[0]
    if value.shape != (len(CAT),) or value.dtype.kind not in "iuf":
        raise ValueError("Нужен профиль по всем сегментам")
    p = value.astype(float)
    if not np.isfinite(p).all() or p.min() < 0 or not np.isclose(p.sum(), 1.0, rtol=1e-6):
        raise ValueError("Некорректные веса сегментов")
    return p / p.sum()


def prepare(pair, base, learned, gray_mm2, white_mm2, *, um_per_px=None) -> dict:
    """Store only numerical profiles and areas. The caller checks suitability and orientation."""
    m = np.asarray(pair)
    if m.shape == (1, 2, 161, 161):
        m = m[0]
    if m.shape != (2, 161, 161) or m.dtype != np.bool_ or np.any(m[0] & ~m[1]) or m[0].sum() < 20 or (m[1] & ~m[0]).sum() < 20:
        raise ValueError("Некорректные контуры для расчёта серии")
    if np.any(m[1, [0, -1]]) or np.any(m[1, :, [0, -1]]):
        raise ValueError("Неполный внешний контур")
    p = _profile(base)
    with np.errstate(divide="raise", invalid="raise", over="raise"):
        initial, alternative = profiles(m, p)
    return dict(
        version=VERSION,
        base=p.tolist(),
        learned=_profile(learned).tolist(),
        initial=_profile(initial).tolist(),
        alternative=_profile(alternative).tolist(),
        white_mm2=_positive(white_mm2),
        gray_mm2=_positive(gray_mm2),
        um_per_px=_positive(um_per_px) if um_per_px is not None else None,
    )


def observation(record: dict, current_scale: float | None = None) -> tuple:
    """Read one persisted profile. Border-only edits can change the physical scale."""
    if not isinstance(record, dict) or record.get("version") != VERSION:
        raise ValueError("Нужен новый расчёт профиля")
    factor = 1.0
    if current_scale is not None and record.get("um_per_px") is not None:
        factor = (_positive(current_scale) / _positive(record["um_per_px"])) ** 2
    areas = [_positive(_positive(record[key]) * factor) for key in ("white_mm2", "gray_mm2")]
    return (*areas, *(_profile(record[key]) for key in ("base", "initial", "alternative", "learned")))


def estimate(distance_mm: list[float], observations: list[tuple]) -> list[dict]:
    """Estimate three paths. Input coordinates increase from head to tail."""
    n = len(observations)
    dist = np.asarray(distance_mm, dtype=float)
    if n < 2 or dist.shape != (n,) or not np.isfinite(dist).all() or np.any(dist < 0):
        raise ValueError("Нужны расстояния минимум для двух срезов")
    # Match the research protocol: normalize at the caudal endpoint before
    # rounding, then convert the rostrally increasing grid to path distances.
    with np.errstate(over="raise", invalid="raise"):
        rostral = np.round(dist[-1] - dist, 4)
        x = rostral[0] - rostral
    if np.any(np.diff(x) < 1.0e-7):
        raise ValueError("Расстояния должны возрастать от головы к хвосту")
    white, gray, base, initial, alt, learned = map(np.asarray, zip(*observations))
    with np.errstate(divide="raise", invalid="raise", over="raise"):
        primary, sparse, multi, support, uncertain = solve(x, white, gray, base, initial, alt, learned)
    rows = []
    for i, (a, b, c) in enumerate(zip(primary, sparse, multi)):
        warnings = []
        if uncertain[i]:
            warnings.append("Слабая опора по соседним срезам, большой разрыв или неоднозначное совмещение с атласом.")
        if max(a, b, c) - min(a, b, c) > 1:
            warnings.append("Серийные методы расходятся более чем на один сегмент.")
        if abs(alt[i].argmax() - c) > 1:
            warnings.append("Оценка по двум профилям расходится с одиночной оценкой формы более чем на один сегмент.")
        rows.append(dict(status="available", reason="", primary=CAT[a], sparse=CAT[b], multi=CAT[c], support=bool(support[i]), warnings=warnings))
    return rows
