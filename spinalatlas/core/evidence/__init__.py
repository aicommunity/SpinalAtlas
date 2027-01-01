"""Дополнительная оценка для поперечного среза взрослой кошки с окраской на миелин."""
from __future__ import annotations

import numpy as np

from .features import normalize
from .model import profiles

__all__ = ["predict", "profiles"]


def predict(upright: dict, sides: dict, *, trusted: bool = True, holdout: int | str | None = None) -> dict[str, np.ndarray]:
    """Используем тот же контур, канал и поворот, что и при основной оценке в pipeline.

    Профили содержат по одному весу для каждого уровня C1…Co2. Все массивы имеют
    одну строку. accepted — проверка качества исходного профиля до поправок.
    """
    masks, ratio = normalize(upright["gm"], upright["cord"])
    sections = [sides[name] for name in ("left", "right")]
    halves = np.stack([s["shape"] for s in sections])
    fractions = np.asarray([s["fraction"] for s in sections], float)
    if not np.all((0 < fractions) & (fractions < 1)):
        raise ValueError("Невозможно сопоставить доли серого вещества на двух половинах среза")
    result = profiles(halves[None], np.array([fractions.mean()]), np.array([ratio]), masks[None], holdout=holdout)
    valid = np.array([trusted], dtype=bool)
    return result | {"masks": masks[None], "valid_geometry": valid, "accepted": valid & (result["mass_1"] >= 0.5)}
