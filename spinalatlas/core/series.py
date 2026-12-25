"""Серия срезов одного мозга: уровни определяются вместе, при одном условии — вдоль мозга уровень не возвращается назад.

Проверка на другой кошке (3D-модель Harnie), случайные срезы, ответ в пределах одного сегмента, миелин: в шейном утолщении
3 среза — 0,82 по одному и 0,86 вместе, 10 срезов — 0,81 и 0,90; в поясничном 3 среза — 0,67 и 0,74, 10 — 0,66 и 0,81,
20 — 0,67 и 0,82. Короткая серия может и навредить (8 % случаев на трёх срезах из поясницы), поэтому результат
только предлагается, а решение остаётся за человеком.
"""
from __future__ import annotations

import numpy as np

from . import level
from .segments import order

ENOUGH = 10  # с этого числа срезов порядок помогает в большинстве серий


def _segment(position: str) -> str:
    return position.split("_")[0]


def together(rows: list[dict[str, float]]) -> list[dict]:
    """rows — вероятности позиций атласа для срезов от ростральных к каудальным. Порядок позиций — как в атласе."""
    if not rows:
        return []
    ids = list(rows[0])
    p = np.array([[r[i] for i in ids] for r in rows])
    path, names, out = level.monotone_path(p), order(ids), []
    for q, k in zip(p, path):
        seg = level.by_segment(q, ids)
        own, joint = max(seg, key=seg.get), _segment(ids[k])
        out.append({"own": own, "position": ids[k], "joint": joint, "moved": abs(names.index(own) - names.index(joint)), "joint_probability": seg[joint],
                    "segments": {s: round(seg.get(s, 0.0), 4) for s in names}})
    return out
