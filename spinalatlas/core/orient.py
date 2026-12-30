"""Не лежит ли срез боком или вверх ногами: форма серого вещества сравнивается с атласом в четырёх положениях.

Программа только предупреждает и сама снимок не поворачивает. Порог выбран на 103 сечениях другой кошки (3D-модель Harnie),
то есть на тех же данных, где измерен: верно лежащий срез вызывает предупреждение в 1 случае из 103, лежащий боком замечен
почти всегда (103 и 102), перевёрнутый — в 81. Молчание программы не доказывает, что поворот верный.
"""
from __future__ import annotations

import numpy as np

from . import harnie, level

MARGIN = 1.10  # во сколько раз форма должна быть ближе к атласу в другом положении


def _nearest(sides: list[dict], ref: list[dict]) -> float:
    return float(np.mean([level.distance([q], ref, "iou_shape")[0].min() for q in sides]))


def _better(distance: list[float]) -> int:
    """На сколько четвертей против часовой стрелки стоит довернуть снимок. 0 — менять нечего."""
    arr = np.asarray(distance, float)
    if not np.isfinite(arr).any():
        return 0
    k = int(np.nanargmin(arr))
    if k == 0:
        return 0
    if not np.isfinite(arr[0]):
        return k
    if arr[k] <= 0:
        return k if arr[0] > 0 else 0
    return k if arr[0] / arr[k] > MARGIN else 0


def from_ring(ring: np.ndarray, ref: list[dict]) -> int:
    """ring — край серого вещества в пикселях снимка: y идёт вниз. Канал не нужен: у лежащего боком среза он находится неверно."""
    c = np.asarray(ring, float) * [1, -1]
    centered = c - c.mean(0)
    span = float(np.abs(centered).max()) if centered.size else 0.0
    if span <= 0 or not np.isfinite(span):
        return 0
    c = centered / span * 3
    out = []
    for _ in range(4):
        try:
            out.append(_nearest([level.from_polygon(h) for h in harnie.halves(harnie.upright_full(c)[0]).values()], ref))
        except (ValueError, AttributeError, IndexError):  # в этом положении половины не разделились
            out.append(float("nan"))
        c = np.c_[-c[:, 1], c[:, 0]]
    return _better(out)
