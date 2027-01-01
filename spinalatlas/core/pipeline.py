"""Сквозная обработка среза: контуры -> сегмент -> совмещение -> карта пластин -> отчёт."""
from __future__ import annotations

import html
import json
from pathlib import Path

import cv2
import numpy as np
from shapely.geometry import Polygon, box, mapping
from shapely.ops import unary_union

from . import align, atlas, io, level, map_quality, measure, orient, regions, register, report, segment, segments


def axis_tilt(gm: np.ndarray, canal, *, max_deg: float = 10.0) -> tuple[float, float]:
    """Наклон срединной линии в градусах: поворот вокруг канала с наибольшей зеркальной симметрией."""
    return align.tilt_around_canal(gm, canal, max_deg=max_deg)


class Frame:
    """Связь координат половины среза (x латерально, y дорсально) с пикселями исходного снимка."""

    def __init__(self, canal, tilt: float, side: str, scale: float):
        a = np.radians(tilt)
        self.r = np.array([[np.cos(a), np.sin(a)], [-np.sin(a), np.cos(a)]])  # снимок -> выпрямленный
        self.c, self.s, self.k = np.array(canal, float), -1 if side == "left" else 1, float(scale)
        self.tilt, self.side = float(tilt), side

    def to_half(self, px):
        q = (np.asarray(px, float) * self.k - self.c) @ self.r.T
        return np.c_[self.s * q[:, 0], -q[:, 1]]

    def to_image(self, xy):
        xy = np.asarray(xy, float)
        return (np.c_[self.s * xy[:, 0], -xy[:, 1]] @ self.r + self.c) / self.k

    def to_dict(self) -> dict:
        return {"kind": "frame", "canal": self.c.tolist(), "tilt": self.tilt, "side": self.side, "scale": self.k}

    @classmethod
    def from_dict(cls, data: dict) -> Frame:
        return cls(data["canal"], data["tilt"], data["side"], data["scale"])


def poly_map(p, f):
    def one(q):
        return Polygon(f(np.array(q.exterior.coords)), [f(np.array(h.coords)) for h in q.interiors])
    gs = [one(q) for q in getattr(p, "geoms", [p]) if q.geom_type == "Polygon" and q.area > 0]
    return gs[0] if len(gs) == 1 else unary_union([g.buffer(0) for g in gs])


def mask_polygon(mask: np.ndarray, k: float) -> Polygon:
    """Контур маски в пикселях исходного снимка."""
    cs, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)
    return Polygon(max(cs, key=cv2.contourArea)[:, 0] / k).buffer(0.5 / k, join_style="mitre").simplify(0.5 / k)


def _best(seg: dict[str, float]) -> tuple[str, float]:
    """Самый вероятный сегмент и вероятность вместе с двумя соседями."""
    best, order = max(seg, key=seg.get), list(seg)
    n = order.index(best)
    return best, sum(seg[s] for s in order[max(0, n - 1):n + 2])


def read_edits(cfg: dict) -> dict | None:
    """До чтения снимка проверяем диапазон и обводки, в том числе из сохранённой правки."""
    root = cfg.get("atlas_dir", segments.BUILTIN)
    chosen = cfg.get("position")
    valid = segments.allowed(segments.about(root)["positions"], cfg["level"].get("limit"), chosen)
    edits = json.loads(io.resolve(cfg["atlas"]).read_text(encoding="utf-8")) if cfg.get("atlas") else None
    if not any(regions.load(i, edits, root) for i in ([chosen] if chosen else valid)):
        raise ValueError(f"нет обводки для позиции {chosen}" if chosen else "в допустимом диапазоне нет обводок")
    return edits


def pick(order: list[str], prob: dict[str, float], cfg: dict, edits: dict | None) -> tuple[list[str], list[str], dict[str, float], float]:
    """Варианты уровня для карты, более вероятные позиции без обводки, веса вариантов и сколько вероятности они покрывают."""
    root = cfg.get("atlas_dir", segments.BUILTIN)
    chosen = cfg.get("position")
    valid = set(segments.allowed(prob, cfg["level"].get("limit"), chosen))
    eligible = [i for i in order if i in valid and prob[i] > 0 and np.isfinite(prob[i])]
    known = [i for i in eligible if regions.load(i, edits, root)]
    if chosen and chosen not in known:
        raise ValueError(f"у позиции {chosen} нет обводки или допустимого положительного веса")
    if not known:
        raise ValueError("нет допустимой позиции с обводкой и положительным весом")
    traced = known[:cfg["candidates"]]
    skipped = [i for i in eligible[:eligible.index(traced[-1])] if i not in traced]
    if chosen:  # вариант назвал человек: карта строится по нему, остальные показывают, где они не согласны
        traced = [chosen, *(i for i in traced if i != chosen)][:cfg["candidates"]]
    total = sum(prob[i] for i in traced)
    return traced, skipped, {i: prob[i] / total for i in traced}, total


def _largest_poly(g) -> Polygon:
    """После buffer(0) самопересекающийся контур может стать MultiPolygon: берём самую крупную часть."""
    parts = [q for q in getattr(g, "geoms", [g]) if q.geom_type == "Polygon" and q.area > 0]
    if not parts:
        raise ValueError("контур имеет нулевую площадь")
    return max(parts, key=lambda q: q.area)


def _conditional(shape: np.ndarray, fraction: float, ref: np.ndarray, usual: dict | None, sd: float, allowed: np.ndarray) -> np.ndarray:
    """Нормируем внутри диапазона. Мягкое ограничение не должно превратиться в запрет при округлении exp к нулю."""
    p = np.maximum(np.asarray(shape[allowed], dtype=float), np.finfo(float).tiny)
    if not np.isnan(fraction):
        if usual:
            diff = level._gray_to_white([fraction])[0] - level._gray_to_white(ref[allowed]) - usual["log_shift"]
            error = (diff / usual["log_sd"]) ** 2
            with np.errstate(over="ignore"):
                p = p * np.exp(-0.5 * (error - error.min()))
        else:
            # Снимаем общий штраф до деления на малый разброс, сохраняя различия даже на далёком диапазоне.
            error = np.log(fraction / ref[allowed]) ** 2
            with np.errstate(over="ignore"):
                p = p * np.exp(-0.5 * (error - error.min()) / sd / sd)
    if not np.isfinite(p).all() or p.sum() <= 0:
        raise ValueError("не удалось оценить веса позиций в допустимом диапазоне")
    out = np.zeros_like(shape, dtype=float)
    out[allowed] = np.maximum(p / p.sum(), np.finfo(float).tiny)
    return out


def estimate_level(sides: dict, ref: dict, cfg: dict, trust: bool = True, *, v2: bool = False) -> dict:
    """trust — контур похож на бабочку. По негодному контуру не судят ни о сегменте, ни о возрасте.

    cfg["age"]: adult или young — возраст животного известен, "" — неизвестен. Без этого ключа о возрасте ничего не говорится.
    v2=True включает равный априор по сегментам (устраняет 1,5× смещение 3- vs 2-позиционных сегментов)
    и логарифмическое объединение половин с контролем асимметрии.
    """
    ids, measure_name, age = list(ref), cfg.get("measure", "iou_shape"), cfg.get("age")
    age_days = cfg.get("age_days")
    cal_key = "iou_stretch_v2" if (v2 and measure_name == "iou_stretch") else measure_name
    cal = level.load_calibration(cal_key)
    usual = level.age_params(age or "", age_days, v2=v2) if (age or (v2 and age_days is not None)) else None
    ref_list = list(ref.values())
    frac = np.array([r["fraction"] for r in ref_list])
    prior = level.segment_prior(ids) if v2 else None
    by_side, shape_only, min_dist, extra = {}, {}, {}, {}
    unrestricted = np.ones(len(ids), bool)
    valid = set(segments.allowed(ids, cfg.get("limit")))
    allowed = np.array([i in valid for i in ids])
    sd = cfg.get("fraction_log_sd", 0.6)
    for k, q in sides.items():
        if v2:
            raw_d = level.distance([q], ref_list, measure_name)[0]
            min_dist[k] = float(np.min(raw_d)) if raw_d.size else float("inf")
            med = float(np.median(raw_d))
            sc = raw_d / med if med > 0 else raw_d
        else:
            sc = level.scores(q, ref_list, (measure_name,))
        p = level.probabilities(sc, cal["temperature"], prior=prior)
        shape_only[k] = p
        by_side[k] = _conditional(p, q["fraction"], frac, usual, sd, allowed)
    if cfg.get("limit"):  # сегмент известен человеку: остальные позиции не рассматриваются
        order = segments.order(ids)
        lo, hi = sorted(order.index(s) for s in cfg["limit"])
        free_sides = {k: _conditional(shape_only[k], q["fraction"], frac, usual, sd, unrestricted) for k, q in sides.items()}
        free = level.fuse_sides(free_sides, unrestricted, min_dist)[0] if v2 else np.mean(list(free_sides.values()), 0)
        best, mass = _best(level.by_segment(free, ids))
        extra = {"limit": [order[lo], order[hi]], "unlimited": {"best_segment": best, "mass_within_1": mass}}
    whole = float(np.mean([q["fraction"] for q in sides.values()]))
    if v2:
        shape_fused, _ = level.fuse_sides(shape_only, unrestricted, min_dist)
        p, side_weights = level.fuse_sides(by_side, allowed, min_dist)
        extra["bilateral_agreement"] = level.bilateral_agreement(by_side, ids, side_weights)
    else:
        shape_fused = np.mean(list(shape_only.values()), 0)
        p = np.mean(list(by_side.values()), 0)
    if (age is not None or (v2 and age_days is not None)) and trust and measure_name == "iou_stretch" and np.isfinite(whole):
        looks = level.seems(shape_fused * allowed, whole, frac, age or "", age_days=age_days if v2 else None, v2=v2)
        expected_group = age or ("adult" if age_days is None or int(age_days) >= 180 else "young")
        if looks != expected_group:
            extra["age"] = {"seems": looks}
    if usual is not None:
        eff_group = age or ("adult" if age_days is None or int(age_days) >= 180 else "young")
        extra["age"] = {"group": eff_group, **usual, **extra.get("age", {})}
    seg = level.by_segment(p, ids)
    best, mass = _best(seg)
    if trust and mass < cfg["min_mass"] and not cfg.get("limit") and measure_name == "iou_stretch" and (z := level.zone(seg)):
        extra["zone"] = z
    return {"extra": extra, "ids": ids, "p": p, "segments": seg, "best_segment": best, "mass_within_1": mass, "refused": mass < cfg["min_mass"] or not trust,
            "sides": {k: max((s := level.by_segment(v, ids)), key=s.get) for k, v in by_side.items()},
            "shape_only": level.by_segment(shape_fused, ids), "calibration": cal | ({"measure": measure_name} if measure_name != "iou_shape" else {})}


def consensus(maps: dict, weights: dict, shape, z: float, main: str | None = None, *, preserve_holes: bool = True) -> tuple[list[str], np.ndarray, np.ndarray]:
    """Метка с наибольшим весом и её доля. maps: вариант -> области в пикселях снимка, z — уменьшение растра.

    main — вариант, выбранный человеком: метки берутся из него, доля показывает, сколько веса с ними согласно.
    """
    names = sorted({r["name"] for m in maps.values() for r in m}, key=lambda n: regions.ORDER.index(n))
    votes = np.zeros((len(names), *shape), np.float32)
    for pid, regs in maps.items():
        lab = np.full(shape, -1, np.int32)
        for r in sorted(regs, key=lambda r: -r["polygon"].area):
            for g in getattr(r["polygon"], "geoms", [r["polygon"]]):
                if g.geom_type == "Polygon":
                    rings = [g.exterior, *g.interiors] if preserve_holes else [g.exterior]
                    cv2.fillPoly(lab, [np.round(np.array(ring.coords) * z).astype(np.int32) for ring in rings], names.index(r["name"]))
        for i in range(len(names)):
            votes[i] += weights[pid] * (lab == i)
        if pid == main:
            own = lab
    if main is not None:
        return names, own, np.where(own >= 0, np.take_along_axis(votes, np.maximum(own, 0)[None], 0)[0], 0)
    agree = votes.max(0)
    labels = votes.argmax(0)
    labels[agree == 0] = -1
    return names, labels, agree


def turned(img: np.ndarray, quarter: int) -> np.ndarray:
    """Снимок, повёрнутый на четверть оборота против часовой стрелки quarter раз."""
    return np.ascontiguousarray(np.rot90(img, quarter % 4)) if quarter % 4 else img


def feat(g, **p) -> dict:
    return {"type": "Feature", "geometry": mapping(g), "properties": p}


def zoned(level_result: dict) -> str:
    return f", отдел {level_result['zone']['name']}" if level_result.get("zone") else ""


def told(cfg: dict, hint: int, doubts: list[str] | None = None) -> dict:
    """Чего в обычном результате нет: выбор человека, предупреждение о повороте, сомнения в контуре, имя атласа."""
    src = segments.about(cfg.get("atlas_dir", segments.BUILTIN))
    return ({"atlas": {k: src[k] for k in ("id", "species", "source")}} if cfg.get("name_atlas") else {}) | ({"position": cfg["position"]} if cfg.get("position") else {}) | ({"turn_hint": hint} if hint else {}) | ({"doubts": doubts} if doubts else {})


def silent(share: float, stage: str) -> None:
    """Ход работы никому не сообщается."""


def species_issue(cfg: dict) -> str:
    """Без выбора вида в проекте нет оснований применять видовой атлас."""
    if "specimen" not in cfg:
        return ""  # внутренняя проверка алгоритмов на заранее заданном эталоне
    species = ((cfg["specimen"] or {}).get("species") or "").strip().casefold()
    expected = segments.about(cfg.get("atlas_dir", segments.BUILTIN))["species"].casefold()
    if not species:
        return "Вид животного неизвестен. Укажите его в проекте и повторите расчёт."
    if species != expected:
        return f"Для вида «{species}» нет подходящего атласа. Перенос с другого вида отключён."
    return ""


def refuse(cfg: dict, out: Path, gray: Polygon, origin: str, reason: str, lev: dict | None = None, extra: tuple = (), count: int | None = None, hint: int | None = None,
           issue: dict | None = None, doubts: list[str] | None = None, *, upright: dict | None = None, sides: dict | None = None, section: dict | None = None, after_init=None) -> dict:
    """Сохранить только наблюдения и объяснение, не строя атласную карту."""
    from .section_research import integration
    data = {"refused": True, "best_segment": None, "mass_within_1": 0.0, "positions": {}, "segments": {}}
    if lev:
        data.update(lev["extra"])
        data.update(mass_within_1=float(lev["mass_within_1"]), segments=lev["segments"], calibration=lev["calibration"])
    result = {"id": cfg["id"], "reason": reason, "level": data, "candidates": [], "regions": [], "sure_share": None,
              "contour": cfg.get("contour"), "um_per_px": cfg.get("um_per_px"), "neurons": count, "inside": None}
    if hint:
        result["turn_hint"] = hint
    if issue:
        result["map_issue"] = issue
    if doubts:
        result["doubts"] = doubts
    # В v4 независимая оценка и данные для серии считаются даже при отказе основной карты (если контур валиден).
    if lev is not None and upright is not None and sides is not None and section is not None:
        integration.attach(result, cfg, upright, sides, section)
    if after_init is not None:
        after_init(result)
    io.write_json(out / "result.json", result)
    features = [feat(gray, name="gray_matter", origin=origin), *extra]
    io.write_json(out / "contours.geojson", {"type": "FeatureCollection", "units": "px", "quarter_turns": cfg.get("quarter_turns", 0), "features": features})
    page = out / "report.html"
    turn = f"<p>Проверьте поворот снимка. Возможно, его нужно повернуть ещё {report.TURN[hint]}.</p>" if hint and map_quality.checked(cfg) else ""
    note = "Назначения и площади не рассчитаны." if issue and issue["code"] == "invalid_geometry" else "Перенос областей не выполнялся."
    extra_html = report.research(result["level"])
    page.write_text('<!doctype html><html lang="ru"><meta charset="utf-8"><title>Отказ</title><h1>Карта не построена</h1>'
                    f'<p>{html.escape(reason)}</p>{turn}<p>Контуры сохранены отдельно. {note}</p>{extra_html}</html>', encoding="utf-8")
    return {"report": str(page), "text": "Карта не построена. " + reason, "out": str(out), "result": result}


def position_issue(cfg: dict, lev: dict, position: str, doubts: list[str]) -> dict | None:
    """Максимумы по отдельным позициям и по сумме внутри сегмента могут различаться."""
    best = lev["best_segment"]
    if map_quality.checked(cfg) and map_quality.mismatch(best, position):
        if cfg.get("position") == position:
            doubts.append(map_quality.manual_warning(best, position))
        else:
            return {"code": "position_mismatch", "segment": best, "position": position}
    return None


def run_config(cfg: dict, out: Path | None = None, say=silent) -> dict:
    """Обрабатывает срез по его окраске. Без папки out создаёт новую в runs."""
    from . import pipeline_neun
    known = {"myelin": run, "neun": pipeline_neun.run}
    if cfg["stain"] not in known:
        raise ValueError(f"окраска не поддерживается: {cfg['stain']}")
    out = io.new_run(cfg["id"], cfg) if out is None else io.stamp(out, cfg)
    return known[cfg["stain"]](cfg, out, say)


def run(cfg: dict, out: Path, say=silent) -> dict:
    from .section_research import integration

    is_v2 = map_quality.v2(cfg)
    atlas_dir = cfg.get("atlas_dir", segments.BUILTIN)
    edits = read_edits(cfg)
    say(0.02, "Чтение снимка")
    img = turned(io.imread(cfg["image"]), cfg.get("quarter_turns", 0))
    say(0.05, "Контуры среза и серого вещества")
    trace = json.loads(io.resolve(cfg["gray"]).read_text(encoding="utf-8")) if cfg.get("gray") else None
    s = segment.myelin(img, gray=trace and trace["xy"], center=trace and trace.get("canal"), edge=trace and trace.get("cord"),
                       how=cfg.get("contour", "rules"), atlas_dir=atlas_dir, trim_tongue=is_v2, adaptive=is_v2)
    k = s["scale"]
    ring = np.array(mask_polygon(s["gm"], k).exterior.coords)
    if s["canal"] is None:
        hint = orient.from_ring(ring, [level.from_atlas(v) for v in atlas.load(atlas_dir).values()])
        raise segment.NotFound("центральный канал не найден. " + (f"Похоже, срез нужно повернуть ещё {report.TURN[hint]}. " if hint else "Проверьте поворот среза. ")
                               + "Канал можно указать и вручную вместе с контуром серого вещества")
    tilt, symmetry = axis_tilt(s["gm"], s["canal"], max_deg=align.MAX_TILT_DEG if is_v2 else 10.0)
    if is_v2 and abs(tilt) >= align.TILT_WARN_DEG:
        s["doubts"] = [*s["doubts"], f"Большой наклон оси среза ({tilt:+.0f}°): проверьте поворот снимка"]
    rot = cv2.getRotationMatrix2D(s["canal"], tilt, 1)
    upright = {n: cv2.warpAffine(s[n], rot, s["gm"].shape[::-1], flags=cv2.INTER_NEAREST) for n in ("gm", "cord")}

    say(0.2, "Сегмент среза")
    def stop(reason: str, estimate=None, issue=None, check_turn=False, with_sides=None):
        cord = feat(mask_polygon(s["cord"], k), name="cord", origin="manual" if trace and trace.get("cord") else "image")
        canal = {"type": "Feature", "geometry": {"type": "Point", "coordinates": (np.array(s["canal"]) / k).tolist()},
                 "properties": {"name": "canal", "origin": "manual" if trace and trace.get("canal") else "image" if s["canal_seen"] else "computed"}}
        hint = orient.from_ring(ring, list(ref.values())) if estimate is not None or check_turn else None
        return refuse(cfg, out, mask_polygon(s["gm"], k), "manual" if trace else "image", reason, estimate, (cord, canal), hint=hint, issue=issue,
                      doubts=s["doubts"] if map_quality.checked(cfg) else None,
                      upright=upright if with_sides is not None else None, sides=with_sides, section=s if with_sides is not None else None)

    if issue := species_issue(cfg):
        return stop(issue)
    at = atlas.load(atlas_dir)
    ref = {i: level.from_atlas(v) for i, v in at.items()}
    sides = {n: level.from_masks(upright["gm"], upright["cord"], s["canal"], n) for n in ("left", "right")}
    lev = estimate_level(sides, ref, cfg["level"], trust=segment.NOT_BUTTERFLY not in s["doubts"], v2=is_v2)
    if lev["refused"] and ("specimen" in cfg or map_quality.checked(cfg)):
        if segment.NOT_BUTTERFLY in s["doubts"]:
            if map_quality.checked(cfg):
                return stop(f"Причина отказа — {segment.NOT_BUTTERFLY}.", check_turn=True)
            return stop("Контур не похож на серое вещество. Проверьте снимок, поворот и границы.")
        return stop("Сегмент определён неуверенно. Проверьте контур или задайте диапазон по протоколу.", lev, with_sides=sides)
    order = [lev["ids"][i] for i in lev["p"].argsort()[::-1]]
    prob = dict(zip(lev["ids"], map(float, lev["p"])))
    hint = orient.from_ring(ring, list(ref.values()))
    traced, skipped, weights, total = pick(order, prob, cfg, edits)
    if issue := position_issue(cfg, lev, traced[0], s["doubts"]):
        return stop(map_quality.conflict(lev["best_segment"], traced[0]), lev, issue, with_sides=sides)

    gm_px = _largest_poly(Polygon(trace["xy"]).buffer(0)) if trace else mask_polygon(s["gm"], k)
    cord_px = mask_polygon(s["cord"], k)
    if trace and trace.get("cord"):
        cord_px = _largest_poly(Polygon(trace["cord"]).buffer(0))
    maps, reg, halves = {i: [] for i in traced}, {}, []
    for step, side in enumerate(("left", "right")):
        say(0.45 + 0.2 * step, "Совмещение с атласом")
        fr = Frame(s["canal"], tilt, side, k)
        target = poly_map(gm_px, fr.to_half).buffer(0).intersection(box(0, -1e5, 1e5, 1e5))
        target = max(getattr(target, "geoms", [target]), key=lambda g: g.area)
        halves.append(feat(poly_map(target, fr.to_image), name="half", side=side))
        for i in traced:
            regs = regions.load(i, edits, atlas_dir)
            body = regions.main_body(at[i]["gray_matter"], regs)
            t = register.fit(body, target, anchor_canal=bool(s["canal_seen"]) if is_v2 else False, version=2 if is_v2 else 1)
            reg[f"{i}_{side}"] = register.quality(t, body, target)
            pts = np.array(body.segmentize(0.05).exterior.coords)[:-1]
            grid = np.vstack([pts, register._grid(body)[::7]])
            reg[f"{i}_{side}"]["points_atlas_mm"] = grid.round(4).tolist()
            reg[f"{i}_{side}"]["points_image_px"] = fr.to_image(t(grid)).round(2).tolist()
            if is_v2:
                reg[f"{i}_{side}"]["exact"] = {"transform": t.to_dict(), "frame": fr.to_dict()}
            for r in regions.warp(regs, t):
                inter = r["polygon"].intersection(target)
                g = poly_map(inter, fr.to_image)
                # Жесткий аффинный перенос (to_image) гомеоморфен: если inter валиден, самопересечение в g — артефакт float64.
                if is_v2 and inter.is_valid and not g.is_valid:
                    g = g.buffer(0)
                if g.area > 0:
                    maps[i].append({**r, "polygon": g, "side": side})

    if map_quality.checked(cfg) and (issue := map_quality.invalid_region(maps)):
        return stop(map_quality.geometry_reason(issue), lev, {"code": "invalid_geometry", "segment": lev["best_segment"], **issue})
    say(0.85, "Карта пластин и отчёт")
    z = k
    names, lab, agree = consensus(maps, weights, s["gm"].shape, z, cfg.get("position"), preserve_holes=map_quality.checked(cfg))
    lab[s["gm"] == 0], agree[s["gm"] == 0] = -1, 0
    if not cfg.get("position"):
        lab[(agree == 0)] = -1
    inside = s["gm"] > 0
    sure = (agree >= cfg["min_agreement"]) & inside
    stats = []
    for i, n in enumerate(names):
        a = lab == i
        if a.any():
            stats.append({"name": n, "level": regions.level_of(n), "area": float(a.sum() / inside.sum()), "sure": float((sure & a).sum() / a.sum())})
    size = measure.add(stats, "area", gm_px.area, cfg.get("um_per_px"))

    # Файлы. Половины серого вещества нужны, чтобы человек мог двигать границы пластин на срезе
    for n, m in (("cord", s["cord"]), ("gray_matter", s["gm"])):
        io.imwrite(out / f"mask_{n}.tif", cv2.resize(m * 255, img.shape[1::-1], interpolation=cv2.INTER_NEAREST))
    io.imwrite(out / "labels.tif", (lab + 1).astype(np.uint8))
    io.imwrite(out / "agreement.tif", (agree * 255).astype(np.uint8))
    canal_px = (np.array(s["canal"]) / k).tolist()
    fs = [feat(cord_px, name="cord", origin="manual" if trace and trace.get("cord") else "image"), feat(gm_px, name="gray_matter", origin="manual" if trace else "image"),
          {"type": "Feature", "geometry": {"type": "Point", "coordinates": canal_px}, "properties": {"name": "canal", "origin": "manual" if trace and trace.get("canal") else "image" if s["canal_seen"] else "computed"}}]
    fs += [feat(r["polygon"], name=r["name"], level=r["level"], origin="atlas", side=r["side"], candidate=i, weight=weights[i],
                virtual_border=r["virtual_border"], atlas_status=r["status"]) for i in traced for r in maps[i]] + halves
    (out / "contours.geojson").write_text(json.dumps({"type": "FeatureCollection", "units": "px повёрнутого снимка" if cfg.get("quarter_turns") else "px", "quarter_turns": cfg.get("quarter_turns", 0), "features": fs}, ensure_ascii=False), encoding="utf-8")
    io.write_json(out / "transforms.json", reg)
    res = {"id": cfg["id"], "canal_px": canal_px, "tilt_deg": tilt, "symmetry": symmetry, "fraction": float(s["gm"].sum() / s["cord"].sum()),
           "labels_scale": float(z),
           "level": {"refused": bool(lev["refused"]), "best_segment": lev["best_segment"], "mass_within_1": float(lev["mass_within_1"]),
                     "by_side": lev["sides"], "segments": lev["segments"], "shape_only": lev["shape_only"], "positions": prob, "calibration": lev["calibration"], **lev["extra"]},
           "candidates": traced, "weights": weights, "probability_covered": total, "higher_but_not_traced": skipped,
           "label_codes": {n: i + 1 for i, n in enumerate(names)}, "sure_share": float(sure.sum() / inside.sum()), "regions": stats, **size}
    res |= told(cfg, hint, s["doubts"]) | ({"contour": cfg["contour"]} if cfg.get("contour", "rules") != "rules" else {})
    if trace:
        a = s["auto"]
        res["auto_contour_dice"] = float(2 * (a & s["gm"]).sum() / (a.sum() + s["gm"].sum())) if a is not None else None
    integration.attach(res, cfg, upright, sides, s)
    io.write_json(out / "result.json", res)
    page = report.build(out, cfg, res, reg, img, s, maps, traced, names, lab, agree, {i: at[i] for i in traced})
    text = (f"сегмент: {'отказ' + zoned(lev['extra']) if lev['refused'] else lev['best_segment']} (±1 сегмент: {lev['mass_within_1']:.0%}); варианты: "
            + ", ".join(f"{i} {prob[i]:.0%}" for i in traced) + f"\nуверенная часть карты: {res['sure_share']:.0%}")
    if extra := res["level"].get("research"):
        text += ("\nДополнительная оценка — " + extra.get("segment", "нет ответа") + ". Исследовательский расчёт. " + extra["message"]).rstrip()
    say(1.0, "Готово")
    return {"report": str(page), "text": text, "out": str(out), "result": res}
