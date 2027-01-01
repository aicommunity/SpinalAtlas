"""Источники знаний: места мотонейронов, мышечные пулы и пластины из других работ. Показываются поверх карты, в расчёт не входят.

Файл описывает пулы и пластины в координатах позиций встроенного атласа (мм, одна половина, начало в канале). На срез они переезжают
тем же совмещением, что и пластины атласа, поэтому пересчитывать готовые карты не нужно. Открытые источники входят в программу
(`resources/sources`), остальные загружают файлом: они хранятся только в рабочем пространстве и в архив проекта не попадают.
"""
from __future__ import annotations

import csv
import hashlib
import io as stdio
import json
import re
from functools import lru_cache
from pathlib import Path
from typing import Literal, Optional

import numpy as np
import shapely
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from scipy.interpolate import RBFInterpolator
from shapely.errors import GEOSException
from shapely.geometry import Polygon
from shapely.ops import unary_union

from ..core.map_quality import valid
from ..core.paths import RESOURCES
from ..core.pipeline import Frame
from ..core.pipeline_neun import AxisFrame
from ..core.register import Transform
from ..core.report import COLORS
from ..core.segments import about
from .sections import SectionError, write_json

FORMAT = "spinalatlas-source"
LIMIT = 20 << 20
BUILTIN = RESOURCES / "sources"
Ring = list[tuple[float, float]]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)


class Pool(_Strict):
    muscle: str = Field(..., max_length=120)
    group: str = Field("", max_length=20)
    cells: int = Field(0, ge=0)  # сколько мотонейронов снято с рисунков
    chance: Optional[float] = Field(None, ge=0, le=1)  # у какой доли животных пул есть на этом уровне
    at: tuple[float, float]
    rings: list[Ring] = Field(..., min_length=1, max_length=20)  # ядро: где лежит основная часть клеток
    wide: list[Ring] = Field(default_factory=list, max_length=20)  # с учётом различий между животными
    points: Ring = Field(default_factory=list, max_length=5000)


class Group(_Strict):
    group: str = Field(..., max_length=20)
    cells: int = Field(0, ge=0)
    rings: list[Ring] = Field(..., max_length=20)


class Region(_Strict):
    name: str = Field(..., max_length=20)
    ring: Ring = Field(..., min_length=3)


class Motor(_Strict):
    rings: list[Ring] = Field(..., min_length=1, max_length=20)


class Level(_Strict):
    motor: list[Motor] = Field(default_factory=list, max_length=1)  # где лежат мотонейроны, без деления на мышцы
    pools: list[Pool] = Field(default_factory=list, max_length=300)
    groups: list[Group] = Field(default_factory=list, max_length=100)
    regions: list[Region] = Field(default_factory=list, max_length=300)


class Look(_Strict):
    title: str = Field(..., max_length=200)
    color: str = Field(..., pattern=r"^#[0-9a-fA-F]{6}$")


class Source(_Strict):
    format: Literal["spinalatlas-source"]
    schema_: Literal[1] = Field(..., alias="schema")
    id: str = Field(..., pattern=r"^[a-z0-9][a-z0-9-]{0,40}$")
    title: str = Field(..., min_length=1, max_length=200)
    source: str = Field(..., max_length=500)
    rights: str = Field(..., min_length=1, max_length=300)
    about: str = Field("", max_length=2000)
    check: str = Field("", max_length=1000)
    species: str = Field(..., max_length=80)
    latin: str = Field("", max_length=80)
    age: Optional[Literal["adult", "young"]] = None
    atlas: str = Field(..., max_length=80)  # в координатах какого атласа
    units: Literal["mm"] = "mm"
    groups: dict[str, Look] = Field(default_factory=dict)
    muscles: dict[str, str] = Field(default_factory=dict)
    positions: dict[str, Level] = Field(..., min_length=1, max_length=200)


@lru_cache(8)
def _read(p: Path, stamp: float) -> dict:
    return json.loads(p.read_text(encoding="utf-8"))


def _project_entry(entry: dict):
    """Точная функция отображения координат атласа (мм) -> пиксели снимка, если записана в transforms.json."""
    exact = entry.get("exact")
    if isinstance(exact, dict) and "transform" in exact and "frame" in exact:
        t = Transform.from_dict(exact["transform"])
        fd = exact["frame"]
        fr = AxisFrame.from_dict(fd) if fd.get("kind") == "axis_frame" else Frame.from_dict(fd)
        return lambda xy: fr.to_image(t(xy))
    return None


@lru_cache(64)
def _moves(run: Path, stamp: float) -> dict[str, tuple[np.ndarray, np.ndarray, object]]:
    """Куда совмещение перенесло точки атласа: вариант и половина -> миллиметры атласа, пиксели и точное преобразование."""
    d = json.loads((run / "transforms.json").read_text(encoding="utf-8"))
    return {
        k: (np.array(v["points_atlas_mm"]), np.array(v["points_image_px"]), _project_entry(v))
        for k, v in d.items() if "points_image_px" in v or "exact" in v
    }


def digest(data: dict) -> str:
    payload = json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(payload.encode()).hexdigest()


def _valid_ring(ring: Ring) -> bool:
    try:
        return len(ring) >= 3 and np.isfinite(ring).all() and valid(Polygon(ring))
    except (ValueError, TypeError, GEOSException):
        return False


def checked_overlay(overlay: dict) -> dict:
    """Проверяем именно передаваемые координаты после привязки и округления. Снимок на диске не меняем."""
    warnings = list(overlay.get("warnings", []))
    levels = {}
    for pid, sources in overlay["levels"].items():
        levels[pid] = {}
        for sid, source in sources.items():
            for kind, entries in source.items():
                for entry in entries:
                    rings = entry.get("rings", [])
                    if not rings or not all(_valid_ring(r) for r in [*rings, *entry.get("wide", [])]):
                        label = entry.get("name") or entry.get("muscle") or entry.get("group") or "зона мотонейронов"
                        side = "слева" if entry["side"] == "left" else "справа"
                        warnings.append(f"{pid}, {sid}, {label} {side}. Область скрыта из-за нарушения геометрии наложения.")
                        continue
                    levels[pid].setdefault(sid, {}).setdefault(kind, []).append(entry)
    return {**overlay, "levels": levels, **({"warnings": warnings} if warnings else {})}


class Sources:
    def __init__(self, workspace: Path):
        self.root = Path(workspace) / "sources"

    def path(self, sid: str) -> Path:
        if re.fullmatch(r"[a-z0-9][a-z0-9-]{0,40}", sid):
            for p in (BUILTIN / f"{sid}.json", self.root / f"{sid}.json"):
                if p.is_file():
                    return p
        raise SectionError("нет такого источника", 404)

    def _every(self) -> list[dict]:
        return [self.get(p.stem) for root in (BUILTIN, self.root) for p in sorted(root.glob("*.json"))]

    def get(self, sid: str) -> dict:
        p = self.path(sid)
        return _read(p, p.stat().st_mtime)

    def _about(self, d: dict) -> dict:
        levels = d["positions"].values()
        return {"sha256": digest(d), **{k: d.get(k) for k in ("id", "title", "source", "rights", "about", "check", "species", "age", "groups", "muscles")}, "positions": list(d["positions"]),
                "builtin": (BUILTIN / f"{d['id']}.json").is_file(), "motor": any(q.get("motor") for q in levels), "pools": any(q.get("pools") for q in levels), "regions": any(q.get("regions") for q in levels)}

    def all(self) -> list[dict]:
        return [self._about(d) for d in self._every()]

    def add(self, data: bytes) -> dict:
        if len(data) > LIMIT:
            raise SectionError("файл источника слишком велик", 413)
        try:
            raw = json.loads(data.decode("utf-8-sig"))
        except (UnicodeDecodeError, ValueError) as e:
            raise SectionError("это не файл источника знаний", 422) from e
        if not isinstance(raw, dict) or raw.get("format") != FORMAT:
            raise SectionError("это не файл источника знаний", 422)
        try:
            d = Source.model_validate(raw).model_dump(by_alias=True, mode="json")
        except ValidationError as e:
            first = e.errors()[0]
            raise SectionError(f"в файле источника ошибка: {'.'.join(map(str, first['loc']))[:80]} — {first['msg'][:120]}", 422) from e
        here = about()
        if d["atlas"] != here["id"] or set(d["positions"]) - set(here["positions"]):
            raise SectionError(f"источник сделан для другого атласа: {d['atlas'][:40]}", 422)
        if (BUILTIN / f"{d['id']}.json").is_file():
            raise SectionError("такой источник уже входит в программу", 409)
        write_json(self.root / f"{d['id']}.json", d)
        return self._about(d)

    def delete(self, sid: str) -> None:
        p = self.path(sid)
        if p.parent == BUILTIN:
            raise SectionError("источник входит в программу, удалить его нельзя", 409)
        p.unlink()

    def freeze(self, run: Path, species: str) -> str:
        """Храним наложение только в этом пространстве. В архив уходит один отпечаток."""
        result = json.loads((run / "result.json").read_text(encoding="utf-8"))
        overlay = self.on_map(run, list(result.get("candidates") or []), species)
        key = digest(overlay)
        write_json(self.root / "overlays" / f"{key}.json", overlay)
        return key

    def saved(self, key: str) -> dict | None:
        if not isinstance(key, str) or not re.fullmatch(r"[a-f0-9]{64}", key):
            return None
        try:
            overlay = json.loads((self.root / "overlays" / f"{key}.json").read_text(encoding="utf-8"))
            return checked_overlay(overlay) if digest(overlay) == key else None
        except (OSError, ValueError, KeyError, TypeError):
            return None

    def on_map(self, run: Path, candidates: list[str], species: str = "") -> dict:
        """Мотонейроны, пулы и пластины источников в пикселях снимка для каждого варианта уровня."""
        kin = species.strip().casefold()
        used = [d for d in self._every() if kin and d["species"].strip().casefold() == kin]
        out = {"sources": [self._about(d) for d in used], "moved": True, "levels": {c: {} for c in candidates}}
        if not used:
            return out
        t = run / "transforms.json"
        moves = _moves(run, t.stat().st_mtime) if t.is_file() else {}
        out["moved"] = bool(moves)  # расчёт прежней сборки мог не записать совмещение
        for c in candidates:
            found = [d for d in used if c in d["positions"]]
            sides = {s: moves[f"{c}_{s}"] for s in ("left", "right") if f"{c}_{s}" in moves}
            if not found or not sides:
                continue
            flat, slots = [], []
            for d in found:
                q = d["positions"][c]
                for kind in ("motor", "pools", "groups", "regions"):
                    for n, v in enumerate(q.get(kind) or []):
                        for part in ("rings", "wide"):
                            for ring in v.get(part) or ([v["ring"]] if "ring" in v and part == "rings" else []):
                                slots.append((d["id"], kind, n, part, len(flat), len(ring)))
                                flat += ring
            if not flat:
                continue
            xy = np.array(flat, float)
            for side, (a, b, exact_fn) in sides.items():
                if exact_fn is not None:
                    px = np.round(exact_fn(xy), 1).tolist()
                else:
                    a, keep = np.unique(a.round(4), axis=0, return_index=True)
                    px = np.round(RBFInterpolator(a, b[keep], kernel="thin_plate_spline", neighbors=min(60, len(a)))(xy), 1).tolist()
                rings: dict[tuple, dict[str, list]] = {}
                for sid, kind, n, part, start, size in slots:
                    rings.setdefault((sid, kind, n), {}).setdefault(part, []).append(px[start:start + size])
                for (sid, kind, n), r in rings.items():
                    d = next(q for q in found if q["id"] == sid)
                    v = d["positions"][c][kind][n]
                    row = {"side": side, "rings": r.get("rings", [])}
                    if kind == "motor":
                        row |= {"color": "#c2571a"}
                    elif kind == "regions":
                        row |= {"name": v["name"], "color": COLORS.get(v["name"], "#888888")}
                    else:
                        row |= {"group": v["group"], "cells": v["cells"], "color": (d["groups"].get(v["group"]) or {}).get("color", "#c0392b")}
                        if kind == "pools":
                            row |= {"muscle": v["muscle"], "title": d["muscles"].get(v["muscle"], v["muscle"]), "wide": r.get("wide", []), "chance": v.get("chance")}
                    out["levels"][c].setdefault(sid, {}).setdefault(kind, []).append(row)
        return checked_overlay(out)


def _union_rings(rings: list[Ring]):
    polys = []
    for r in rings:
        if len(r) < 3:
            continue
        p = Polygon(r)
        if not p.is_valid:
            p = p.buffer(0)
        if not p.is_empty and p.area > 0:
            polys.append(p)
    if not polys:
        return None
    return polys[0] if len(polys) == 1 else unary_union(polys)


def _count_in_rings(rings: list[Ring], xs: np.ndarray, ys: np.ndarray) -> int:
    if not len(xs) or not rings:
        return 0
    geom = _union_rings(rings)
    if geom is None:
        return 0
    return int(np.count_nonzero(shapely.contains_xy(geom, xs, ys)))


def _read_neuron_xy(neurons_csv: Path, turns: int, width: int, height: int) -> tuple[np.ndarray, np.ndarray, int]:
    """Координаты нейронов в пикселях повёрнутого снимка (как в view._neurons) и число внутри серого вещества."""
    if not neurons_csv.is_file():
        return np.empty(0, float), np.empty(0, float), 0
    xs: list[float] = []
    ys: list[float] = []
    inside_gray = 0
    t = turns % 4
    with open(neurons_csv, encoding="utf-8-sig", newline="") as f:
        for r in csv.DictReader(f):
            x, y, w, h = float(r["x_px"]), float(r["y_px"]), width, height
            for _ in range(t):
                x, y, w, h = y, w - 1 - x, h, w
            xs.append(x)
            ys.append(y)
            state = r.get("assignment")
            if state is not None:
                if state != "outside":
                    inside_gray += 1
            elif r.get("region") not in ("", "вне серого вещества", "outside"):
                inside_gray += 1
    return np.asarray(xs, float), np.asarray(ys, float), inside_gray


def pool_table(neurons_csv: Path, overlay: dict, variant: str, *, turns: int = 0, width: int = 0, height: int = 0) -> dict:
    """Подсчёт нейронов по мотонейронным пулам (ядро 50 % и широкая зона 90 %), группам мышц и зоне ChAT."""
    xs, ys, inside_gray = _read_neuron_xy(neurons_csv, turns, width, height)
    has_neurons = neurons_csv.is_file()
    level_data = (overlay.get("levels") or {}).get(variant) or {}
    meta_by_id = {s["id"]: s for s in (overlay.get("sources") or [])}
    out_sources: list[dict] = []

    for sid, sdata in level_data.items():
        meta = meta_by_id.get(sid) or {"id": sid, "title": sid, "source": "", "groups": {}}
        group_look = meta.get("groups") or {}

        # 1. Зона мотонейронов (например, встроенный ChAT)
        motor_entries = sdata.get("motor") or []
        motor_row = None
        if motor_entries:
            ml = sum(_count_in_rings(e.get("rings") or [], xs, ys) for e in motor_entries if e.get("side") == "left")
            mr = sum(_count_in_rings(e.get("rings") or [], xs, ys) for e in motor_entries if e.get("side") == "right")
            motor_row = {"left": ml, "right": mr, "total": ml + mr}

        # 2. Группы мышц
        grp_acc: dict[str, dict] = {}
        for e in sdata.get("groups") or []:
            g = e.get("group") or ""
            rec = grp_acc.setdefault(g, {
                "group": g,
                "title": (group_look.get(g) or {}).get("title", g),
                "color": e.get("color") or (group_look.get(g) or {}).get("color", "#c0392b"),
                "left": 0,
                "right": 0,
            })
            c = _count_in_rings(e.get("rings") or [], xs, ys)
            if e.get("side") == "left":
                rec["left"] += c
            elif e.get("side") == "right":
                rec["right"] += c
        groups_out = [{**r, "total": r["left"] + r["right"]} for r in grp_acc.values()]

        # 3. Отдельные мышечные пулы (50 % ядро и 90 % зона разброса)
        pool_acc: dict[str, dict] = {}
        for e in sdata.get("pools") or []:
            m = e.get("muscle") or ""
            g = e.get("group") or ""
            rec = pool_acc.setdefault(m, {
                "muscle": m,
                "title": e.get("title") or m,
                "group": g,
                "group_title": (group_look.get(g) or {}).get("title", g),
                "color": e.get("color") or (group_look.get(g) or {}).get("color", "#c0392b"),
                "chance": e.get("chance"),
                "has_wide": False,
                "core_left": 0,
                "core_right": 0,
                "wide_left": 0,
                "wide_right": 0,
            })
            core_rings = e.get("rings") or []
            wide_rings = e.get("wide") or []
            if wide_rings:
                rec["has_wide"] = True
            c_core = _count_in_rings(core_rings, xs, ys)
            c_wide = _count_in_rings(wide_rings or core_rings, xs, ys)
            if e.get("side") == "left":
                rec["core_left"] += c_core
                rec["wide_left"] += c_wide
            elif e.get("side") == "right":
                rec["core_right"] += c_core
                rec["wide_right"] += c_wide

        pools_out = [
            {
                **r,
                "core_total": r["core_left"] + r["core_right"],
                "wide_total": r["wide_left"] + r["wide_right"],
            }
            for r in pool_acc.values()
        ]
        pools_out.sort(key=lambda r: (-r["core_total"], -r["wide_total"], -(r["chance"] or 0.0), r["title"].casefold()))

        if motor_row is not None or groups_out or pools_out:
            out_sources.append({
                "id": sid,
                "title": meta.get("title") or sid,
                "source": meta.get("source") or "",
                "motor": motor_row,
                "groups": groups_out,
                "pools": pools_out,
            })

    return {
        "variant": variant,
        "has_neurons": has_neurons,
        "total_neurons": int(len(xs)),
        "inside_gray": int(inside_gray),
        "sources": out_sources,
    }


POOL_CSV_COLUMNS = (
    "variant", "source_id", "source_title", "kind", "group", "group_title",
    "muscle", "muscle_title", "chance",
    "core_left", "core_right", "core_total",
    "wide_left", "wide_right", "wide_total", "section_inside_gray",
)


def pool_table_csv(table: dict) -> str:
    """Таблица нейронов по мышечным пулам в CSV с UTF-8 BOM (открывается в Excel без сбоя кодировки)."""
    buf = stdio.StringIO()
    w = csv.DictWriter(buf, POOL_CSV_COLUMNS, lineterminator="\n")
    w.writeheader()
    variant = table.get("variant", "")
    inside_gray = table.get("inside_gray", 0)
    for src in table.get("sources") or []:
        if src.get("motor"):
            m = src["motor"]
            w.writerow({
                "variant": variant, "source_id": src["id"], "source_title": src["title"],
                "kind": "motor_zone", "group": "", "group_title": "", "muscle": "", "muscle_title": "Мотонейронная зона",
                "chance": "", "core_left": m["left"], "core_right": m["right"], "core_total": m["total"],
                "wide_left": "", "wide_right": "", "wide_total": "", "section_inside_gray": inside_gray,
            })
        for g in src.get("groups") or []:
            w.writerow({
                "variant": variant, "source_id": src["id"], "source_title": src["title"],
                "kind": "group", "group": g["group"], "group_title": g["title"], "muscle": "", "muscle_title": "",
                "chance": "", "core_left": g["left"], "core_right": g["right"], "core_total": g["total"],
                "wide_left": "", "wide_right": "", "wide_total": "", "section_inside_gray": inside_gray,
            })
        for p in src.get("pools") or []:
            w.writerow({
                "variant": variant, "source_id": src["id"], "source_title": src["title"],
                "kind": "pool", "group": p["group"], "group_title": p["group_title"],
                "muscle": p["muscle"], "muscle_title": p["title"],
                "chance": "" if p["chance"] is None else round(float(p["chance"]), 4),
                "core_left": p["core_left"], "core_right": p["core_right"], "core_total": p["core_total"],
                "wide_left": p["wide_left"] if p["has_wide"] else "",
                "wide_right": p["wide_right"] if p["has_wide"] else "",
                "wide_total": p["wide_total"] if p["has_wide"] else "",
                "section_inside_gray": inside_gray,
            })
    return "\ufeff" + buf.getvalue()
