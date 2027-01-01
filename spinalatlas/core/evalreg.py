"""Проверка совмещения: известная деформация и перенос между соседними позициями атласа."""
from __future__ import annotations

import numpy as np
from scipy.interpolate import RBFInterpolator
from shapely.geometry import Polygon

from . import atlas, io, regions, register

TRACED = ["L3_R", "L3_C", "L4_R", "L4_M", "L4_C", "L5_R", "L5_M", "L5_C", "L6_R", "L6_M", "L6_C"]


def region_of(pid: str) -> str:
    """Отдел мозга; утолщения отдельно."""
    s = pid.split("_")[0]
    if s in ("C1", "C2", "C3", "C4"):
        return "C1-C4"
    if s.startswith("C") and not s.startswith("Co") or s == "T1":
        return "C5-T1"
    if s.startswith("T"):
        return "T2-T13"
    return "L1-L2" if s in ("L1", "L2") else "L3-L7" if s.startswith("L") else "S1-Co2"


def random_warp(gm: Polygon, rng, strength: float):
    """Аффинное преобразование и плавная деформация; срединная линия остаётся на месте."""
    x0, y0, x1, y1 = gm.bounds
    w = x1 - x0
    g = np.stack(np.meshgrid(np.linspace(x0, x1, 4), np.linspace(y0, y1, 5)), -1).reshape(-1, 2)
    d = rng.normal(0, strength * w, g.shape)
    d[:, 0] *= np.clip((g[:, 0] - x0) / (0.3 * w), 0, 1)
    f = RBFInterpolator(g, d, kernel="thin_plate_spline")
    m = np.array([[rng.uniform(0.85, 1.15), 0], [rng.uniform(-0.1, 0.1), rng.uniform(0.85, 1.15)]])

    def h(p):
        q = np.asarray(p, float) + f(p)
        q[:, 0] = np.where(np.asarray(p)[:, 0] <= 1e-9, 0, np.maximum(q[:, 0], 0))
        return 70 * q @ m.T
    return h


def evaluate(cfg: dict, run) -> dict:
    at = atlas.load()
    rng = np.random.default_rng(cfg["seed"])
    out, rows = {}, []
    for strength in cfg["strengths"]:
        err, base = [], []
        for pid in TRACED:
            regs = regions.load(pid)
            gm = regions.main_body(at[pid]["gray_matter"], regs)
            inner = np.vstack([np.array(r["polygon"].exterior.coords) for r in regs])
            inner = inner[[gm.exterior.distance(p) > 0.03 and gm.contains(p) for p in __import__("shapely").points(inner)]]
            for _ in range(cfg["repeats"]):
                h = random_warp(gm, rng, strength)
                target = Polygon(h(np.array(gm.segmentize(0.02).exterior.coords))).buffer(0)
                t = register.fit(gm, target, anchor_canal=False, version=2)
                w = target.bounds[2] - target.bounds[0]
                err.append(np.linalg.norm(t(inner) - h(inner), axis=1) / w)
                base.append(np.linalg.norm(t.linear(inner) - h(inner), axis=1) / w)
        e, b = np.concatenate(err), np.concatenate(base)
        out |= {f"synthetic_{strength}_median": float(np.median(e)), f"synthetic_{strength}_p95": float(np.percentile(e, 95)),
                f"synthetic_{strength}_affine_only_median": float(np.median(b))}
    a1, lam, whole = {}, {}, {}
    ids = [i for i in at if regions.load(i)]
    for a, b in zip(ids[:-1], ids[1:]):
        main = a in TRACED and b in TRACED  # критерий плана задан на L3-L6, остальное сообщается отдельно
        for src, dst in ((a, b), (b, a)):
            ra, rb = regions.load(src), regions.load(dst)
            ga, gb = (regions.main_body(at[k]["gray_matter"], r) for k, r in ((src, ra), (dst, rb)))
            t = register.fit(ga, gb, anchor_canal=True, version=2)
            got = regions.warp(ra, t)
            for store, names in ((a1 if main else {}, regions.A1.get), (lam if main else {}, lambda n: n if n != "?" else None)):
                x, y = regions.group(got, names), regions.group(rb, names)
                for k in sorted(x.keys() & y.keys()):
                    store.setdefault(k, []).append(regions.dice(x[k], y[k]))
            x, y = regions.group(got, regions.A1.get), regions.group(rb, regions.A1.get)
            for k in sorted(x.keys() & y.keys()):
                whole.setdefault((region_of(dst), k), []).append(regions.dice(x[k], y[k]))
            rows.append({"from": src, "to": dst, "main": main, **register.quality(t, ga, gb)})
    io.write_json(run / "pairs.json", rows)
    out |= {"весь атлас, вывернутых пар": sum(r["jacobian_min"] <= 0 for r in rows), "весь атлас, пар": len(rows)}
    out |= {f"весь атлас, {d}, {k} (медиана; худший)": f"{np.median(v):.2f}; {min(v):.2f}" for (d, k), v in whole.items()}
    rows = [r for r in rows if r["main"]]
    out |= {f"A1 {k}": float(np.median(v)) for k, v in a1.items()}
    out["A1_median_min"] = min(float(np.median(v)) for v in a1.values())
    out |= {f"A2-A3 {k} (медиана; худший)": f"{np.median(v):.2f}; {min(v):.2f}" for k, v in lam.items()}
    out |= {"pairs_jacobian_min": min(r["jacobian_min"] for r in rows), "pairs_contour_dice_min": min(r["contour_dice"] for r in rows),
            "pairs_inverse_error_max": max(r["inverse_error_max"] for r in rows)}
    return out
