"""Учёт исходных форм и фактических выборок при обучении сети контура."""
from __future__ import annotations

import hashlib
import re
from collections import Counter
from pathlib import Path

import numpy as np


def digest(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def excluded_groups(labels, animals: list[int]) -> tuple[str, ...]:
    """Один номер SPARC исключается сразу для всех представленных отделов."""
    groups = {str(c): int(m[1]) for c in labels if (m := re.fullmatch(r"sparc(\d+)[A-Za-z]*", str(c)))}
    if absent := set(animals) - set(groups.values()):
        raise ValueError(f"Нет форм SPARC с номерами {sorted(absent)}")
    return tuple(sorted(k for k, animal in groups.items() if animal in animals))


def inventory(labels, ids, excluded: tuple[str, ...], optimization: list[int], statistics: list[int]) -> dict:
    keys = [(str(c), str(n)) for c, n in zip(labels, ids, strict=True)]
    if len(set(keys)) != len(keys):
        raise ValueError("Повторный идентификатор формы в одном источнике")
    included = [key for key in keys if key[0] not in excluded]
    samples = [{"source": c, "id": n, "optimization": a, "statistics": b}
               for (c, n), a, b in zip(included, optimization, statistics, strict=True)]
    return {"available": dict(Counter(c for c, _ in keys)), "excluded": list(excluded), "samples": samples}


def selection(path: Path, animals: list[int]) -> tuple[str, ...]:
    with np.load(path, allow_pickle=False) as data:
        return excluded_groups(data["cat"], animals)
