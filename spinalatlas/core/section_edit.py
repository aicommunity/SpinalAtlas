"""Режим Б: человек двигает границы пластин прямо на срезе, программа пересобирает области, площади и принадлежность нейронов.

Правка начинается с карты готового расчёта. Граница, общая для двух соседних областей, — одна линия, поэтому после сдвига
нет ни щелей, ни перекрытий. Собираются области тем же кодом, что и в атласе, и в тех же миллиметрах: иначе допуски
замыкания (lamina.JOIN_MM) потеряли бы смысл. Линии, которых человек не касался, берутся из расчёта без упрощения.
"""
from __future__ import annotations

import csv
import json
from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np
import shapely
from shapely.geometry import LineString, Point, Polygon, shape
from shapely.ops import nearest_points, polygonize, unary_union

from . import atlas, io, lamina, map_quality, measure, regions, report, segments

GRID = 0.05  # пикселей: до этой точности сводятся общие границы соседних областей
SIMPLE_MM = 0.008  # упрощение линий для правки
REACH_MM = 0.5  # на столько граница продлевается до края серого вещества
CROSS_MM2 = 0.01  # безымянный осколок, который остаётся, если сдвинутая линия чуть задела соседнюю
THIN_MM = 0.04  # непокрытая полоса у́же этого делится между соседями, шире — становится областью «?»


class NoBorders(ValueError):
    """Править нечего: в этом расчёте нет того, с чего начинать."""


@dataclass
class Half:
    side: str
    outline: Polygon
    lines: list[np.ndarray]  # как в расчёте
    simple: list[list[list[float]]]  # то же для правки, немногими точками
    labels: list[tuple[str, float, float]]


@dataclass
class Base:
    main: str
    mm: float  # миллиметров атласа в пикселе снимка
    halves: list[Half]
    original: list[dict] | None = None  # измеренная карта NeuN, включая незаполненные промежутки между областями


def _polygons(g) -> list[Polygon]:
    return [q for q in getattr(g, "geoms", [g]) if q.geom_type == "Polygon" and q.area > 0]


def _scaled(g, k: float):
    return shapely.transform(g, lambda c: c * k)


def _segments(p: Polygon):
    for ring in (p.exterior, *p.interiors):
        c = [tuple(v) for v in ring.coords]
        yield from ((min(q), max(q)) for q in zip(c[:-1], c[1:]))


def _borders(regs: list[Polygon], mm: float) -> tuple[list, set]:
    """Отрезки, общие для двух разных областей, и точки, где такие границы выходят на край карты.

    После переноса из атласа общая граница соседей может разойтись на сотые доли пикселя. Поэтому карта сначала
    разбивается на грани, осколки между двойными линиями отдаются соседу, и лишь затем берутся границы.
    """
    faces = [g for g in polygonize(shapely.union_all([p.boundary for p in regs], grid_size=GRID))]
    tree = shapely.STRtree(regs)
    owner = []
    for g in faces:
        at = g.representative_point()
        inside = [i for i in tree.query(at) if regs[i].contains(at)]
        owner.append(min(inside, key=lambda i: regs[i].area) if inside else -1)
    sides: dict[tuple, list[int]] = {}
    for n, g in enumerate(faces):
        for q in _segments(g):
            sides.setdefault(q, []).append(n)
    size = lambda q: float(np.hypot(q[0][0] - q[1][0], q[0][1] - q[1][1]))
    thin = THIN_MM / 4 / mm
    for n in sorted(range(len(faces)), key=lambda n: faces[n].area):
        if faces[n].area * mm ** 2 < lamina.MIN_FACE_MM2 or faces[n].buffer(-thin).is_empty:
            near: dict[int, float] = {}
            for q in _segments(faces[n]):
                for k in sides[q]:
                    if k != n and owner[k] >= 0:
                        near[owner[k]] = near.get(owner[k], 0) + size(q)
            if near:
                owner[n] = max(near, key=near.get)
    inner, rim = [], set()
    for q, ns in sides.items():
        ids = {owner[n] for n in ns}
        if len(ns) == 2 and len(ids) == 2 and -1 not in ids:
            inner.append(q)
        elif len(ns) == 1 or -1 in ids:
            rim.update(q)
    return inner, rim


def _half(side: str, outline: Polygon, regs: list[tuple[str, Polygon]], mm: float) -> Half:
    thin = THIN_MM / 2 / mm
    regs = [(n, q) for n, p in regs for q in _polygons(p) if q.area * mm ** 2 > lamina.MIN_FACE_MM2]
    bare = outline.difference(unary_union([p for _, p in regs]))
    regs += [("?", g) for q in _polygons(bare.buffer(-thin)) if q.area * mm ** 2 > lamina.SLIVER_MM2 for g in _polygons(q.buffer(1.5 * thin).intersection(bare)) if g.contains(q.representative_point())]
    inner, rim = _borders([p for _, p in regs], mm)
    for at in {v for q in inner for v in q} & rim:  # границу, вышедшую на край карты, довести до края серого вещества
        to = nearest_points(outline.exterior, Point(at))[0].coords[0]
        if 1e-6 < np.hypot(to[0] - at[0], to[1] - at[1]) < REACH_MM / mm:
            inner.append((at, to))
    net = shapely.line_merge(shapely.MultiLineString([list(q) for q in inner])) if inner else LineString()
    lines = [np.array(q.coords) for q in getattr(net, "geoms", [net]) if q.length > 0]
    simple = [np.round(np.array(LineString(q).simplify(SIMPLE_MM / mm).coords), 2).tolist() for q in lines]
    labels = []
    for g in lamina.faces(_scaled(outline.buffer(-GRID), mm), [q * mm for q in lines]):  # по одной подписи на область: имя той пластины, которая занимает её больше
        g = _scaled(g, 1 / mm)
        if g.area * mm ** 2 >= 0.5 * lamina.SLIVER_MM2:
            share: dict[str, float] = {}
            for n, p in regs:
                share[n] = share.get(n, 0) + p.intersection(g).area
            labels.append((max(share, key=share.get), *np.round(g.representative_point().coords[0], 2).tolist()))
    return Half(side, outline, lines, simple, labels)


def load(geometry: str | Path, numbers: str | Path, atlas_dir: str = segments.BUILTIN) -> Base:
    """geometry — contours.geojson расчёта, numbers — его result.json."""
    fs = json.loads(Path(geometry).read_text(encoding="utf-8"))["features"]
    result = json.loads(Path(numbers).read_text(encoding="utf-8"))
    main = result.get("measurement_position") or next(iter(result["candidates"]))
    outline = {f["properties"]["side"]: shape(f["geometry"]) for f in fs if f["properties"]["name"] == "half"}
    if not outline:
        raise NoBorders("этот расчёт сделан прежней сборкой: пересчитайте срез, и границы можно будет править")
    mm = float(np.sqrt(atlas.load(atlas_dir)[main]["gray_matter"].area / np.mean([p.area for p in outline.values()])))
    regs = {s: [(f["properties"]["name"], shape(f["geometry"])) for f in fs if f["properties"].get("candidate") == main and f["properties"]["side"] == s] for s in outline}
    original = None
    if "neurons" in result:
        original = [{"side": side, "name": n, "polygon": q, "origin": "atlas"} for side, rr in regs.items() for n, p in rr for q in _polygons(p)]
    return Base(main, mm, [_half(s, p, regs[s], mm) for s, p in outline.items()], original)


def drawing(base: Base) -> dict:
    """Линии и подписи для редактора, в пикселях повёрнутого снимка."""
    return {"lines": [q for h in base.halves for q in h.simple], "labels": [list(v) for h in base.halves for v in h.labels]}


def _side(base: Base, points: np.ndarray) -> int:
    """К какой половине относится линия или подпись."""
    p = shapely.points(np.asarray(points, float).reshape(-1, 2))
    return int(np.argmin([shapely.distance(h.outline, p).sum() for h in base.halves]))


def _assemble(base: Base, lines: list, labels: list) -> dict:
    """Замкнутые грани из линий редактора. При сборке могут исчезать узкие щели и осколки."""
    known = {json.dumps(s): q for h in base.halves for s, q in zip(h.simple, h.lines)}
    parts: list[dict] = [{"lines": [], "labels": []} for _ in base.halves]
    for q in lines:
        q = [[round(float(x), 2), round(float(y), 2)] for x, y in q]
        if len(q) < 2:
            continue
        own = known.get(json.dumps(q))
        parts[_side(base, np.array(q))]["lines"].append((np.array(q) if own is None else own, own is None))
    for n, x, y in labels:
        parts[_side(base, np.array([[x, y]]))]["labels"].append((n, float(x), float(y)))
    regions, borders, problems, spots = [], [], [], []
    for h, part in zip(base.halves, parts):
        k = base.mm
        # контур чуть уже: конец линии, лежащий точно на нём, из-за округления мог бы его не пересечь
        got, bad = lamina.regions(_scaled(h.outline.buffer(-GRID), k), [q * k for q, _ in part["lines"]], [(n, (x * k, y * k)) for n, x, y in part["labels"]], CROSS_MM2)
        problems += [f"{'слева' if h.side == 'left' else 'справа'}: {t}" for t in bad]
        mine = unary_union([LineString(q) for q, manual in part["lines"] if manual]).buffer(0.6) if any(m for _, m in part["lines"]) else Polygon()
        for r in got:
            p = _scaled(r["polygon"], 1 / k)
            named = {n for n, x, y in part["labels"] if p.contains(Point(x, y))}
            before = {n for n, x, y in h.labels if p.contains(Point(x, y))}
            if len(named) != 1:  # место, где нужна подпись или граница не замкнута
                spots.append(np.round(p.representative_point().coords[0], 1).tolist())
            touched = p.exterior.intersection(mine).length > 0.01 * p.exterior.length
            regions.append({"name": r["name"], "polygon": p, "side": h.side, "origin": "manual" if touched or named != before else "atlas"})
        borders += [{"line": q, "side": h.side, "origin": "manual" if manual else "atlas"} for q, manual in part["lines"]]
    size = {m: sum(LineString(b["line"]).length for b in borders if (b["origin"] == "manual") == m) for m in (True, False)}
    changed = size[True] > 0 or any(r["origin"] == "manual" for r in regions) or len(borders) != sum(len(h.lines) for h in base.halves)
    return {"regions": regions, "borders": borders, "problems": problems, "spots": spots if problems else [], "changed": changed, "manual_share": size[True] / max(size[True] + size[False], 1e-9)}


def _local_edit(original: list[dict], before: list[dict], after: list[dict]) -> list[dict]:
    """Переносим на измеренную карту только места, где правка действительно изменила подпись."""
    # Обе сборки проходят одинаковые округления и заполнение щелей. Разность исключает их общий эффект.
    changes: dict[tuple[str, str], list] = {}
    for a in before:
        for b in after:
            if a["side"] == b["side"] and a["name"] != b["name"]:
                # Осколки меньше ячейки сетки возникают при округлении нетронутой границы.
                for patch in _polygons(a["polygon"].intersection(b["polygon"])):
                    if patch.area >= GRID ** 2:
                        changes.setdefault((a["side"], a["name"]), []).append((b["name"], patch))
    remaining = {(r["side"], r["name"]) for r in after}
    pieces: dict[tuple[str, str], list] = {}
    touched = set()
    for r in original:
        side, name, p = r["side"], r["name"], r["polygon"]
        key = (side, name)
        patches = changes.get(key, [])
        if key not in remaining and len({n for n, _ in patches}) == 1:
            # Переименована вся область. Не оставляем полоску со старым именем на суженной кромке редактора.
            patches = [(patches[0][0], p)]
        for new, patch in patches:
            moved = p.intersection(patch)
            if moved.area >= GRID ** 2:
                pieces.setdefault((side, new), []).extend(_polygons(moved))
                touched.update((key, (side, new)))
                p = p.difference(patch)
        pieces.setdefault(key, []).extend(_polygons(p))
    out = []
    for key, parts in pieces.items():
        manual = key in touched
        for p in (_polygons(unary_union(parts)) if manual else parts):
            out.append({"name": key[1], "side": key[0], "polygon": p, "origin": "manual" if manual else "atlas"})
    return out


def build(base: Base, lines: list, labels: list) -> dict:
    """Области из правки человека. Возвращает области с происхождением, границы, замечания и долю ручных границ."""
    made = _assemble(base, lines, labels)
    if base.original is not None and not made["problems"]:
        if not made["changed"]:
            made["regions"] = base.original
        else:
            before = _assemble(base, **drawing(base))
            if before["problems"]:
                raise NoBorders("исходные границы не удалось собрать без изменения областей")
            made["regions"] = _local_edit(base.original, before["regions"], made["regions"])
    return made


def run(cfg: dict, out: Path, say) -> dict:
    """Пересчитывает результат по границам человека. Сегмент, контур и нейроны остаются из исходного расчёта."""
    from .pipeline import consensus, feat, turned
    from .pipeline_neun import measure_profiles, partition
    say(0.05, "Границы на срезе")
    drawn = json.loads(Path(cfg["borders"]).read_text(encoding="utf-8"))
    old = json.loads(Path(cfg["numbers"]).read_text(encoding="utf-8"))
    if map_quality.checked(cfg) and (reason := map_quality.saved_reason(old, Path(cfg["geometry"]))):
        raise NoBorders(reason)
    base = load(cfg["geometry"], cfg["numbers"], cfg.get("atlas_dir", segments.BUILTIN))
    made = build(base, drawn["lines"], drawn["labels"])
    if made["problems"]:
        raise NoBorders("границы не собираются в области: " + "; ".join(made["problems"][:5]))
    if not made["changed"]:
        raise NoBorders("границы не отличаются от найденных программой: пересчитывать нечего")
    fs = json.loads(Path(cfg["geometry"]).read_text(encoding="utf-8"))["features"]
    gray = shape(next(f["geometry"] for f in fs if f["properties"]["name"] == "gray_matter"))
    weights = old.get("weights") or old["candidates"]
    maps = {i: [{**f["properties"], "polygon": shape(f["geometry"])} for f in fs if f["properties"].get("candidate") == i] for i in weights}
    maps[base.main] = made["regions"]
    if ("neurons" in old) != bool(cfg.get("neurons")):
        raise NoBorders("таблица нейронов не соответствует исходному расчёту")
    if cfg.get("neurons"):
        if "measurement_position" not in old:  # новые карты NeuN уже разбиты без перекрытий
            maps = {i: partition(regs, gray) for i, regs in maps.items()}
        else:
            maps[base.main] = partition(maps[base.main], gray)
    if map_quality.checked(cfg) and (issue := map_quality.invalid_region(maps)):
        raise NoBorders(map_quality.geometry_reason(issue))

    say(0.3, "Площади")
    img = turned(io.imread(cfg["image"]), cfg["quarter_turns"])
    k = min(1.0, 1047 / img.shape[1])
    size = (round(img.shape[0] * k), round(img.shape[1] * k))
    inside = np.zeros(size, np.uint8)
    for g in _polygons(gray):
        cv2.fillPoly(inside, [np.round(np.array(g.exterior.coords) * k).astype(np.int32)], 1)
    names, lab, agree = consensus(maps, weights, size, k, base.main, preserve_holes=map_quality.checked(cfg))
    lab[inside == 0], agree[inside == 0] = -1, 0
    sure = (agree >= cfg["min_agreement"]) & (inside > 0)
    table = []
    for n in sorted({q["name"] for q in made["regions"]}, key=regions.ORDER.index):
        mine, here = [q for q in made["regions"] if q["name"] == n], lab == names.index(n)
        table.append({"name": n, "level": regions.level_of(n), "area": sum(q["polygon"].area for q in mine) / gray.area,
                      "sure": float((sure & here).sum() / max(1, here.sum())), "manual": any(q["origin"] == "manual" for q in mine)})
    res = {k: v for k, v in old.items() if k not in ("gray_mm2", "um_per_px")}
    res |= {"id": cfg["id"], "labels_scale": float(k), "sure_share": float(sure.sum() / max(1, (inside > 0).sum())), "regions": table,
            "manual": {"share": made["manual_share"], "author": drawn.get("author"), "at": drawn.get("updated_at"), "note": drawn.get("note", ""), "base": cfg["base"]}}
    if cfg.get("neurons"):
        say(0.6, "Нейроны")
        with open(cfg["neurons"], encoding="utf-8-sig", newline="") as f:
            rows = list(csv.DictReader(f))
        if not rows or len(rows) != old["neurons"]:
            raise NoBorders("число профилей не совпадает с исходным расчётом")
        h0, w0 = (img.shape[1], img.shape[0]) if cfg["quarter_turns"] % 2 else img.shape[:2]
        pts = np.array([[float(q["x_px"]), float(q["y_px"])] for q in rows], float)
        for _ in range(cfg["quarter_turns"] % 4):
            pts = np.c_[pts[:, 1], w0 - 1 - pts[:, 0]]
            h0, w0 = w0, h0
        res |= measure_profiles(rows, pts, gray, maps, weights, base.main, cfg)
        manual = {r["name"] for r in maps[base.main] if r["origin"] == "manual"}
        for r in res["regions"]:
            r.update(name=r["region"], area=r["area_share"], level=regions.level_of(r["region"]), manual=r["region"] in manual)
        with open(out / "neurons.csv", "w", encoding="utf-8-sig", newline="") as f:
            w = csv.DictWriter(f, list(rows[0]))
            w.writeheader()
            w.writerows(rows)
    else:
        res |= measure.add(table, "area", gray.area, cfg.get("um_per_px"))

    say(0.85, "Отчёт")
    changed = maps if cfg.get("neurons") else {base.main: made["regions"]}
    keep = [f for f in fs if f["properties"].get("candidate") not in changed]
    keep += [feat(q["polygon"], name=q["name"], level=regions.level_of(q["name"]), origin=q["origin"], side=q["side"], candidate=i, weight=weights[i])
             for i, regs in changed.items() for q in regs]
    keep += [feat(LineString(b["line"]), name="border", side=b["side"], origin=b["origin"], **({"author": drawn.get("author"), "at": drawn.get("updated_at")} if b["origin"] == "manual" else {})) for b in made["borders"]]
    turns = cfg["quarter_turns"]
    (out / "contours.geojson").write_text(json.dumps({"type": "FeatureCollection", "units": "px повёрнутого снимка" if turns else "px", "quarter_turns": turns, "features": keep}, ensure_ascii=False), encoding="utf-8")
    io.imwrite(out / "labels.tif", (lab + 1).astype(np.uint8))
    io.imwrite(out / "agreement.tif", (agree * 255).astype(np.uint8))
    io.imwrite(out / "mask_gray_matter.tif", cv2.resize(inside * 255, img.shape[1::-1], interpolation=cv2.INTER_NEAREST))
    io.write_json(out / "result.json", res)
    page = report.edited(out, cfg, res, img, gray, made)
    lev = res["level"]
    text = f"сегмент: {'отказ' if lev['refused'] else lev['best_segment']}, из исходного расчёта\nграницы правил {drawn.get('author') or 'человек'}: вручную проведено {100 * made['manual_share']:.0f} % их длины"
    say(1.0, "Готово")
    return {"report": page, "text": text, "result": res}
