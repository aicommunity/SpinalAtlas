"""Сегменты спинного мозга. Список берётся из атласа: у разных видов он разный.

Отдельно от core.atlas, чтобы очередь и сервер не загружали библиотеки расчёта.
"""
from __future__ import annotations

import json
from collections.abc import Iterable
from functools import lru_cache
from pathlib import Path

from .paths import resolve

BUILTIN = "pkg:atlas"
CAT = [f"C{i}" for i in range(1, 9)] + [f"T{i}" for i in range(1, 14)] + [f"L{i}" for i in range(1, 8)] + [f"S{i}" for i in range(1, 4)] + ["Co1", "Co2"]  # нужен, только чтобы собрать атлас кошки


def order(positions: Iterable[str]) -> list[str]:
    """Сегменты в том порядке, в каком идут позиции атласа, от головы к хвосту. Позиция — «L4_M» или просто «L4»."""
    return list(dict.fromkeys(p.split("_")[0] for p in positions))


def allowed(positions: Iterable[str], limit: list[str] | None, chosen: str | None = None) -> list[str]:
    """Допустимые позиции в порядке атласа. Границы протокола можно задать в любом направлении."""
    ids = list(positions)
    if chosen is not None and chosen not in ids:
        raise ValueError(f"в атласе нет позиции {chosen[:20]}")
    if not limit:
        return ids
    names = order(ids)
    if len(limit) != 2 or not all(s in names for s in limit):
        raise ValueError(f"в атласе нет указанного диапазона сегментов {limit}")
    lo, hi = sorted(names.index(s) for s in limit)
    valid = [i for i in ids if i.split("_")[0] in names[lo:hi + 1]]
    if chosen and chosen not in valid:
        raise ValueError(f"позиция {chosen} вне заданного диапазона {names[lo]}–{names[hi]}")
    return valid


@lru_cache(4)
def _index(path: Path) -> dict:
    d = json.loads(path.read_text(encoding="utf-8"))
    ids = [r["id"] for r in d["positions"]]
    return {"id": d.get("id", path.parent.name), "species": d.get("species", ""), "latin": d.get("latin", ""), "source": d.get("source", ""), "positions": ids, "segments": order(ids)}


def about(atlas_dir: str | Path = BUILTIN) -> dict:
    """Имя атласа, вид животного, источник, позиции и сегменты."""
    return _index(resolve(atlas_dir) / "atlas.json")


SEGMENTS = about()["segments"]
