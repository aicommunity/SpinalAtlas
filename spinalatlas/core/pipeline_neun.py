"""Сквозная обработка среза NeuN: нейроны -> серое вещество -> сегмент -> пластины -> таблица нейронов и отчёт (рубеж 2)."""
from __future__ import annotations

import csv
import json
from collections import Counter
from html import escape
from pathlib import Path

import cv2
import numpy as np
import shapely
from shapely.geometry import Polygon, mapping

from . import assign, atlas, harnie, io, level, map_quality, measure, neurons, orient, regions, register, report, segment, segments
from .pipeline import _largest_poly, estimate_level, feat, mask_polygon, pick, poly_map, position_issue, read_edits, refuse, silent, species_issue, told, zoned

OUT = "вне серого вещества"


class AxisFrame:
    """Половина среза (x латерально, y дорсально, единица — произвольный масштаб) <-> пиксели повёрнутого снимка."""

    def __init__(self, contour_px: np.ndarray, side: str):
        c = np.asarray(contour_px, float) * [1, -1]
        self.o = c.mean(0)
        self.u = 3 / np.abs(c - self.o).max()
        self.poly, self.symmetry, self.tilt, dx, y = harnie.upright_full((c - self.o) * self.u)
        t = np.radians(self.tilt)
        self.m = np.array([[np.cos(t), np.sin(t)], [-np.sin(t), np.cos(t)]])
        self.d = np.array([dx, y])
        self.s = -1 if side == "left" else 1

    def to_half(self, px):
        q = (np.asarray(px, float) * [1, -1] - self.o) * self.u @ self.m - self.d
        return q * [self.s, 1]

    def to_image(self, xy):
        q = np.asarray(xy, float) * [self.s, 1] + self.d
        return (q @ self.m.T / self.u + self.o) * [1, -1]


SOURCES = ("cellpose", "stardist", "manual")


def load_cells(cfg: dict) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Центры клеток, их площади и происхождение: из масок сетей или из разметки человека (спорные точки не считаются)."""
    if cfg.get("points"):
        q = [p for p in json.loads(io.resolve(cfg["points"]).read_text(encoding="utf-8"))["points"] if p["sure"]]
        xy = np.array([[p["x"], p["y"]] for p in q], float).reshape(-1, 2)
        area, source = np.full(len(q), np.nan), np.full(len(q), 2)
    else:
        with np.load(io.resolve(cfg["cells"])) as z:
            xy, area, ids = neurons.labeled_centers(z["labels"].astype(np.int32))
            sources = z["source"]
            if len(ids) and ids[-1] > len(sources):
                raise ValueError("в маске нет источника для части клеток, повторите поиск")
            source = sources[ids - 1]
    if len(xy) < 20:
        raise segment.NotFound(f"нейронов только {len(xy)}: для карты нужно хотя бы 20. Проверьте размер клетки в параметрах поиска или дополните разметку")
    return xy, area, source


def turn(img: np.ndarray, pts: np.ndarray, quarter: int) -> tuple[np.ndarray, np.ndarray]:
    """Поворот на четверть оборота против часовой стрелки quarter раз."""
    for _ in range(quarter % 4):
        pts = np.c_[pts[:, 1], img.shape[1] - 1 - pts[:, 0]]
        img = cv2.rotate(img, cv2.ROTATE_90_COUNTERCLOCKWISE)
    return img, pts


def vote(labels: list[list[str]], weights: list[float], main: int | None = None) -> list[tuple[str, float, str, float]]:
    """Для каждого нейрона: лучшая метка, её вес, вторая метка, её вес. main — вариант, выбранный человеком: метка берётся из него."""
    out = []
    for row in zip(*labels):
        w: dict[str, float] = {}
        for k, v in zip(row, weights):
            w[k or OUT] = w.get(k or OUT, 0) + v
        o = sorted(w.items(), key=lambda t: (main is None or t[0] != (row[main] or OUT), -t[1]))
        out.append((o[0][0], o[0][1], *(o[1] if len(o) > 1 else ("", 0.0))))
    return out


def profile_labels(regs: list[dict], pts: np.ndarray, gray: Polygon) -> list[str]:
    """Внутри контура точка без подписи остаётся неопределённой, вне него не относится к пластине."""
    inside = shapely.contains_xy(gray, pts[:, 0], pts[:, 1])
    return [(v or regions.UNNAMED) if ok else OUT for v, ok in zip(assign.label_points(regs, pts), inside)]


def partition(regs: list[dict], gray: Polygon) -> list[dict]:
    """Делим перекрытия так же, как assign.label_points: меньшая область важнее, при равенстве — последняя."""
    remaining = gray
    result = []
    for r in reversed(sorted(regs, key=lambda r: -r["polygon"].area)):
        p = r["polygon"]
        if not p.is_valid:
            p = p.buffer(0)
        q = p.intersection(remaining)
        if q.area > 0:
            if q.geom_type == "GeometryCollection":
                q = q.buffer(0)  # отсечь отрезки нулевой площади
            result.append({**r, "polygon": q})
            remaining = remaining.difference(p)
    return result[::-1]


def profile_totals(rows: list[dict], areas: dict[str, float], gray_area: float, scale: float | None) -> dict:
    """Измеряем только именованные области положительной площади, в том числе пустые."""
    by_name = {n: [] for n in regions.ORDER if n != regions.UNNAMED and areas.get(n, 0) > 0}
    outside = unassigned = sure = 0
    for r in rows:
        if r["region"] == OUT:
            outside += 1
        elif r["region"] == regions.UNNAMED:
            unassigned += 1
        else:
            by_name[r["region"]].append(r)
            sure += r["sure"]
    table = []
    for n, group in by_name.items():
        count = len(group)
        sizes = [float(r["area_px"]) for r in group if r["area_px"] != ""]
        table.append({"region": n, "neurons": count, "left": sum(r["side"] == "left" for r in group),
                      "right": sum(r["side"] == "right" for r in group), "area_share": areas[n] / gray_area,
                      "sure": sum(r["sure"] for r in group) / count if count else None,
                      "median_area_px": float(np.median(sizes)) if sizes else None})
    size = measure.add(table, "area_share", gray_area, scale, "neurons")
    inside = len(rows) - outside
    assigned = inside - unassigned
    return {"neurons": len(rows), "inside": inside, "assigned": assigned, "unassigned": unassigned, "outside": outside,
            "sure_share": sure / assigned if assigned else None, "regions": table,
            "density_status": "measured" if size else "no_scale", **size}


def measure_profiles(rows: list[dict], pts: np.ndarray, gray: Polygon, maps: dict, weights: dict, main: str, cfg: dict) -> dict:
    """Одна геометрия для счёта и площади. Другие позиции определяют согласие и дают отдельные измерения."""
    labels = {i: profile_labels(maps[i], pts, gray) for i in weights}
    votes = vote(list(labels.values()), list(weights.values()), list(weights).index(main))
    for row, (name, p, alt, w) in zip(rows, votes, strict=True):
        state = "outside" if name == OUT else "unassigned" if name == regions.UNNAMED else "assigned"
        row.update(region=name, weight=round(p, 3), alternative=alt, alternative_weight=round(w, 3),
                   group=regions.A1.get(name, name), sure=int(state == "assigned" and p >= cfg["min_agreement"]),
                   measurement_position=main, assignment=state)
    scale = cfg.get("um_per_px")
    areas, alternatives = {}, {}
    for i, regs in maps.items():
        areas[i] = {n: sum(r["polygon"].area for r in regs if r["name"] == n) for n in regions.ORDER if n != regions.UNNAMED}
        if i != main:
            counts = Counter(labels[i])
            alternatives[i] = [{"region": n, "neurons": counts[n], "area_share": a / gray.area} for n, a in areas[i].items() if a > 0]
            measure.add(alternatives[i], "area_share", gray.area, scale, "neurons")
    # Неразмеченная часть серого вещества не получает фиктивную пластину или плотность.
    covered = sum(areas[main].values())
    if covered > gray.area * (1 + 1e-6):
        raise ValueError("суммарная площадь областей превышает площадь серого вещества")
    return {"measurement_position": main, "candidate_regions": alternatives, "unassigned_area_share": max(0.0, 1 - covered / gray.area),
            **profile_totals(rows, areas[main], gray.area, scale)}


def run(cfg: dict, out: Path, say=silent) -> dict:
    edits = read_edits(cfg)
    say(0.02, "Чтение снимка и нейронов")
    raw = io.imread(cfg["image"])
    centers, area, source = load_cells(cfg)
    img, pts = turn(raw, centers, cfg["quarter_turns"])

    say(0.1, "Контур серого вещества")
    auto = segment.neun(pts, img.shape[:2])
    if cfg.get("gray"):
        trace = json.loads(io.resolve(cfg["gray"]).read_text(encoding="utf-8")) | {"origin": "manual"}
        gm = _largest_poly(Polygon(trace["xy"]).buffer(0))
        m = np.zeros_like(auto["gm"])
        cv2.fillPoly(m, [np.round(np.array(gm.exterior.coords) * auto["scale"]).astype(np.int32)], 1)
        denom = float(m.sum() + auto["gm"].sum())
        auto_dice = float(2 * (m & auto["gm"]).sum() / denom) if denom > 0 else 0.0
    else:
        trace = {"origin": "image", "status": "найден автоматически по расположению нейронов"}
        gm, auto_dice = mask_polygon(auto["gm"], auto["scale"]), None

    if issue := species_issue(cfg):
        return refuse(cfg, out, gm, trace["origin"], issue, count=len(pts))
    say(0.25, "Сегмент среза")
    ring = np.array(gm.segmentize(20).exterior.coords)
    frames = {k: AxisFrame(ring, k) for k in ("left", "right")}
    halves = harnie.halves(frames["left"].poly)
    at = atlas.load(cfg.get("atlas_dir", segments.BUILTIN))
    ref = {i: level.from_atlas(v) for i, v in at.items()}
    lev = estimate_level({k: level.from_polygon(h) for k, h in halves.items()}, ref, cfg["level"])
    if lev["refused"] and ("specimen" in cfg or map_quality.checked(cfg)):
        return refuse(cfg, out, gm, trace["origin"], "Сегмент определён неуверенно. Проверьте нейроны, контур и диапазон.", lev, count=len(pts))
    order = [lev["ids"][i] for i in lev["p"].argsort()[::-1]]
    prob = dict(zip(lev["ids"], map(float, lev["p"])))
    traced, skipped, share_of, _ = pick(order, prob, cfg, edits)
    doubts = []
    if issue := position_issue(cfg, lev, traced[0], doubts):
        return refuse(cfg, out, gm, trace["origin"], map_quality.conflict(lev["best_segment"], traced[0]), lev, count=len(pts), issue=issue)
    weights = list(share_of.values())
    hint = orient.from_ring(ring, list(ref.values()))

    maps, reg, moves = {i: [] for i in traced}, {}, {}  # moves — куда переехали точки атласа: по ним на карту ложатся пулы из других источников
    for step, (side, fr) in enumerate(frames.items()):
        say(0.45 + 0.2 * step, "Совмещение с атласом")
        for i in traced:
            regs = regions.load(i, edits, cfg.get("atlas_dir", segments.BUILTIN))
            body = regions.main_body(at[i]["gray_matter"], regs)
            t = register.fit(body, halves[side])
            reg[f"{i}_{side}"] = register.quality(t, body, halves[side])
            grid = np.vstack([np.array(body.segmentize(0.05).exterior.coords)[:-1], register._grid(body)[::7]])
            moves[f"{i}_{side}"] = {"points_atlas_mm": grid.round(4).tolist(), "points_image_px": fr.to_image(t(grid)).round(2).tolist()}
            for g in regions.warp(regs, t):
                q = g["polygon"].intersection(halves[side])
                if not q.is_empty and (q.area > 0 or not map_quality.checked(cfg)):
                    maps[i].append({**g, "polygon": poly_map(q, fr.to_image), "side": side})

    def reject_geometry(problem):
        issue = {"code": "invalid_geometry", "segment": lev["best_segment"], **problem}
        return refuse(cfg, out, gm, trace["origin"], map_quality.geometry_reason(problem), lev, count=len(pts), issue=issue)

    if map_quality.checked(cfg) and (issue := map_quality.invalid_region(maps)):
        return reject_geometry(issue)
    maps = {i: partition(regs, gm) for i, regs in maps.items()}
    if map_quality.checked(cfg) and (issue := map_quality.invalid_region(maps)):
        return reject_geometry(issue)

    say(0.85, "Таблица нейронов и отчёт")
    half = {k: fr.to_half(pts) for k, fr in frames.items()}
    unit = {k: np.sqrt(h.area) for k, h in halves.items()}
    rows = []
    for n in range(len(pts)):
        side = "left" if half["left"][n, 0] >= 0 else "right"
        x, y = half[side][n] / unit[side]
        rows.append({"id": n + 1, "x_px": float(centers[n, 0]), "y_px": float(centers[n, 1]), "side": side,
                     "x_rel": round(x, 4), "y_rel": round(y, 4), "area_px": int(area[n]) if np.isfinite(area[n]) else "", "source": SOURCES[source[n]]})
    totals = measure_profiles(rows, pts, gm, maps, share_of, traced[0], cfg)
    with open(out / "neurons.csv", "w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, list(rows[0]))
        w.writeheader()
        w.writerows(rows)
    fs = [{"type": "Feature", "geometry": mapping(gm), "properties": {"name": "gray_matter", "origin": trace["origin"], "status": trace["status"]}}]
    fs += [{"type": "Feature", "geometry": mapping(r["polygon"]), "properties": {"name": r["name"], "origin": "atlas", "side": r["side"], "candidate": i, "weight": w}}
           for i, w in zip(traced, weights) for r in maps[i]]
    fs += [feat(poly_map(halves[side], fr.to_image), name="half", side=side) for side, fr in frames.items()]
    (out / "contours.geojson").write_text(json.dumps({"type": "FeatureCollection", "units": "px повёрнутого снимка", "quarter_turns": cfg["quarter_turns"],
                                                      "features": fs}, ensure_ascii=False), encoding="utf-8")
    res = {"id": cfg["id"], **totals,
           "auto_contour_dice": auto_dice, "symmetry": frames["left"].symmetry,
           "level": {"best_segment": lev["best_segment"], "mass_within_1": float(lev["mass_within_1"]), "refused": bool(lev["refused"]),
                     "by_side": lev["sides"], "segments": lev["segments"], "positions": prob, **lev["extra"]},
           "candidates": dict(zip(traced, weights)), "higher_but_not_traced": skipped, "registration": reg, **told(cfg, hint, doubts)}
    io.write_json(out / "result.json", res)
    io.write_json(out / "transforms.json", moves)
    page = _report(out, cfg, res, img, pts, rows, maps, traced, weights, gm)
    text = (f"сегмент: {'отказ' + zoned(lev['extra']) if lev['refused'] else lev['best_segment']} (±1 сегмент: {lev['mass_within_1']:.0%}); варианты: "
            + ", ".join(f"{i} {w:.0%}" for i, w in zip(traced, weights))
            + f"\nпрофилей: {len(rows)}, отнесено к областям {res['assigned']}, без области {res['unassigned']}, вне контура {res['outside']}"
            + (f", уверенных среди отнесённых {res['sure_share']:.0%}" if res["sure_share"] is not None else ""))
    if auto_dice is not None:
        text += f"\nавтоматический контур против ручного: Dice {auto_dice:.2f}"
    say(1.0, "Готово")
    return {"report": str(page), "text": text, "out": str(out), "result": res}


def _report(out, cfg, res, img, pts, rows, maps, traced, weights, gm) -> str:
    z = 1500 / img.shape[1]
    base = cv2.resize(img, None, fx=z, fy=z, interpolation=cv2.INTER_AREA)
    pale = cv2.addWeighted(base, 0.45, np.full_like(base, 255), 0.55, 0)
    color = {**report.COLORS, OUT: "#000000"}
    for r in maps[traced[0]]:
        report._draw(pale, r["polygon"], z, (60, 60, 60), 1)
    for p, r in zip(pts, rows):
        c = tuple(int(v * z) for v in p)
        if r["sure"]:
            cv2.circle(pale, c, 5, report._bgr(color[r["region"]]), -1, cv2.LINE_AA)
        else:
            cv2.circle(pale, c, 5, report._bgr(color[r["region"]]), 2, cv2.LINE_AA)
    report._draw(pale, gm, z, (0, 140, 0), 2)
    report._names(pale, maps[traced[0]], z)
    pct = lambda v: "—" if v is None else f"{100 * v:.0f} %"
    scale = "gray_mm2" in res
    mm = lambda t: "" if not scale else f"<td>{report.ru(t['area_mm2'], 3)}<td>{report.ru(t['density_per_mm2'], 0)}" if "area_mm2" in t else "<td>—<td>—"
    L = res["level"]
    seg = sorted(L["segments"].items(), key=lambda t: -t[1])[:5]
    tr = "".join(f"<tr><td><i style='background:{color[t['region']]}'></i>{t['region']}{' — ' + report.FULL[t['region']] if t['region'] in report.FULL else ''}"
                 f"<td>{t['neurons']}<td>{t['left']}<td>{t['right']}<td>{pct(t['area_share']) if t['region'] != OUT else '—'}{mm(t)}<td>{pct(t['sure'])}" for t in res["regions"])
    figs = []
    for i, w in zip(traced, weights):
        v = base.copy()
        for r in maps[i]:
            report._draw(v, r["polygon"], z, (30, 30, 200), 2)
        report._names(v, maps[i], z)
        q = [res["registration"][f"{i}_{s}"] for s in ("left", "right")]
        figs.append(f"<figure>{report._img(v, i)}<figcaption><b>{report.pos_name(i)}</b>: вероятность {pct(L['positions'][i])}, вес {pct(w)}, "
                    f"изгиб сверх аффинного: медиана {100 * max(k['bend_median'] for k in q):.1f} %, наибольший {100 * max(k['bend_max'] for k in q):.0f} % ширины половины.</figcaption></figure>")
    notes = "".join(f"<li>{escape(n)}" for n in cfg["notes"])
    said = report.told(res)
    head = (f"Предварительный сегмент — {L['best_segment']} плюс-минус один." if not L["refused"] else f"Сегмент уверенно не определён{zoned(L)}, ближе всего {L['best_segment']}.")
    html = f"""<!DOCTYPE html><html lang="ru"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>{escape(cfg['id'])}: нейроны по пластинам</title>
<style>body{{font:16px/1.5 "Segoe UI",sans-serif;color:#222;background:#fff;max-width:1160px;margin:0 auto;padding:24px 16px}}h1{{font-size:26px;margin:0 0 4px}}h2{{font-size:19px;margin:34px 0 8px}}.lead{{font-size:18px}}
img{{width:100%;height:auto;display:block;border:1px solid #ddd}}figure{{margin:0 0 14px}}figcaption{{font-size:14px;color:#444;margin-top:6px}}table{{border-collapse:collapse;font-variant-numeric:tabular-nums}}th,td{{text-align:left;padding:5px 18px 5px 0;border-bottom:1px solid #e3e3e3}}
th{{font-size:14px}}td i{{display:inline-block;width:14px;height:14px;border-radius:7px;margin-right:8px;vertical-align:-2px}}li{{margin-bottom:6px}}.three{{display:grid;grid-template-columns:repeat(auto-fit,minmax(320px,1fr));gap:16px}}</style>
<h1>{escape(cfg['id'])}: нейроны по пластинам</h1>
<p class="lead">Учтено {res['neurons']} профилей, из них {res['assigned']} отнесено к областям, {res['unassigned']} без области внутри серого вещества, {res['outside']} вне контура. Доля уверенных среди отнесённых — {pct(res['sure_share'])}. {head}</p>
{said}<figure>{report._img(pale, 'Нейроны по пластинам')}<figcaption>Каждая точка — нейрон, цвет — пластина. Кольцо вместо точки: варианты уровня расходятся, метка неуверенная. Зелёная линия — край серого вещества ({'обведён вручную' if res['auto_contour_dice'] is not None else 'найден автоматически'}), серые — границы лучшего варианта, {report.pos_name(traced[0])}. Снимок повёрнут дорсальной стороной вверх; какая сторона животного слева, неизвестно.</figcaption></figure>
<table><tr><th>Область<th>Нейронов<th>Слева<th>Справа<th>Доля площади{'<th>Площадь, мм²<th>Плотность, на мм²' if scale else ''}<th>Уверенная метка{tr}</table>
{report.candidate_measurements(res)}
<h2>Сегмент</h2><table><tr><th>Сегмент<th>Вероятность{''.join(f'<tr><td>{k}<td>{pct(v)}' for k, v in seg)}</table><p>По левой половине {L['by_side']['left']}, по правой {L['by_side']['right']}. Использована только форма: внешний контур среза обрезан.</p>
<h2>Варианты совмещения</h2><div class="three">{''.join(figs)}</div><h2>Ограничения</h2><ul>{notes}</ul><p>Таблица всех нейронов: neurons.csv рядом с отчётом.</p></html>"""
    p = out / "report.html"
    p.write_text(html, encoding="utf-8")
    return str(p)
