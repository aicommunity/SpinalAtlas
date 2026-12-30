"""Перенос пластин и ядер атласа на срез и согласие вариантов уровня."""
from __future__ import annotations

import json
from contextlib import contextmanager
from contextvars import ContextVar

import numpy as np
from shapely.geometry import Polygon, box, shape
from shapely.ops import unary_union

from .lamina import LAMINAE, NUCLEI, UNNAMED
from .paths import resolve
from .segments import BUILTIN

# Крупные области A1. CN, CCN и IMM лежат на границе дорсального рога и промежуточной зоны, отнесены к последней.
# Ядра CDN, CoN и ON окружены пластинами VIII-IX, DGC лежит над каналом. LCN находится в белом веществе и рога не имеет
A1 = {**{k: "дорсальный рог" for k in ("I", "II", "III", "IV", "V", "VI")},
      **{k: "промежуточная зона" for k in ("VII", "CN", "CCN", "IML", "IMM", "SPN")},
      **{k: "вентральный рог" for k in ("VIII", "IX", "CDN", "CoN", "ON")},
      **{k: "центральная область" for k in ("X", "DGC")}}

ORDER = [*LAMINAE, *NUCLEI, UNNAMED]
_snapshot: ContextVar[dict[str, dict] | None] = ContextVar("atlas_regions_snapshot", default=None)


@contextmanager
def use_snapshot(edits: dict[str, dict]):
    """Фиксирует обводки на время проверки. Пустая копия означает встроенный атлас без правок."""
    token = _snapshot.set(edits)
    try:
        yield
    finally:
        _snapshot.reset(token)


def current_edits() -> dict[str, dict]:
    """Правки атласа, действующие сейчас: позиция -> её области."""
    return {p.stem: json.loads(p.read_text(encoding="utf-8")) for p in sorted(resolve("atlas_edits/regions").glob("*.geojson"))}


def load(pid: str, edits: dict[str, dict] | None = None, atlas_dir: str = BUILTIN) -> list[dict] | None:
    """Области позиции: правка пользователя, а если её нет — обводка из атласа. edits — правки, записанные вместе с расчётом."""
    if edits is None:
        edits = _snapshot.get()
    if edits is None:
        p = resolve("atlas_edits/regions") / f"{pid}.geojson"
        got = json.loads(p.read_text(encoding="utf-8")) if p.exists() else None
    else:
        got = edits.get(pid)
    if got is None:
        p = resolve(atlas_dir) / "regions" / f"{pid}.geojson"
        if not p.exists():
            return None
        got = json.loads(p.read_text(encoding="utf-8"))
    return [{**f["properties"], "polygon": shape(f["geometry"])} for f in got["features"]]


def main_body(gray: Polygon, regs: list[dict] | None = None) -> Polygon:
    """Серое вещество без вентральной спайки и с заполненным каналом: так его видно на миелиновом срезе."""
    g = gray.union(box(0, -0.12, 0.12, 0.12))
    if regs:
        tail = [r["polygon"] for r in regs if r["name"] == "?" and r["polygon"].bounds[0] < 0.01]
        if tail:
            g = g.difference(unary_union(tail).buffer(1e-3))
    g = g.buffer(0)
    return max(getattr(g, "geoms", [g]), key=lambda q: q.area)


def warp(regs: list[dict], t, step: float = 0.02) -> list[dict]:
    out = []
    for r in regs:
        if r["name"] == "?" and r["polygon"].bounds[0] < 0.01:
            continue
        q = r["polygon"].segmentize(step)
        g = Polygon(t(np.array(q.exterior.coords)), [t(np.array(h.coords)) for h in q.interiors]).buffer(0)
        out.append({**r, "polygon": g})
    return out


def group(regs: list[dict], names) -> dict[str, Polygon]:
    """Объединение областей по имени; names: имя -> группа."""
    out: dict[str, list] = {}
    for r in regs:
        k = names(r["name"])
        if k:
            out.setdefault(k, []).append(r["polygon"])
    return {k: unary_union(v) for k, v in out.items()}


def dice(a, b) -> float:
    denom = a.area + b.area
    return float(2 * a.intersection(b).area / denom) if denom > 0 else 0.0


def level_of(name: str) -> str:
    return "A2" if name in LAMINAE else "A3"
