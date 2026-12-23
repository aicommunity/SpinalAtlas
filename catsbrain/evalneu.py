"""Сравнение детекторов нейронов на размеченных фрагментах и повторяемость на двух панорамах LabNeuN."""
from __future__ import annotations

import csv
from concurrent.futures import ProcessPoolExecutor
from itertools import product

import cv2
import numpy as np

from . import io, neurons

METHODS = {"HSV 2015": neurons.detect_hsv, "классический": neurons.detect_classic}
MARGIN = 150  # запас вокруг фрагмента, чтобы фон и края считались одинаково


def labels(path) -> dict[str, tuple[np.ndarray, np.ndarray]]:
    out: dict[str, list] = {}
    with open(io.resolve(path), encoding="utf-8-sig", newline="") as f:
        for r in csv.DictReader(f):
            out.setdefault(r["tile"], []).append((float(r["x"]), float(r["y"]), int(r["sure"])))
    return {k: (np.array(v)[:, :2], np.array(v)[:, 2] > 0) for k, v in out.items()}


def crop(img, xy, n, margin=MARGIN):
    x, y = xy
    x0, y0 = max(0, x - margin), max(0, y - margin)
    return img[y0:y + n + margin, x0:x + n + margin], (x - x0, y - y0)


def on_tile(fn, img, xy, n, params) -> np.ndarray:
    a, (dx, dy) = crop(img, xy, n)
    lab = fn(a, **params)[dy:dy + n, dx:dx + n]
    return neurons._relabel(lab, max(1, params.get("min_area", 1) // 3))


def _tune_tile(job) -> list[dict]:
    """Все сочетания параметров на одном фрагменте; выполняется в отдельном процессе."""
    cv2.setNumThreads(1)
    name, a, off, n, params, pts, sure = job
    x, y = off
    out = []
    late = ("min_area", "min_radius")
    done = {}  # толщина и площадь применяются последними, остальное считается один раз
    for p in params:
        key = tuple(v for k, v in p.items() if k not in late)
        if key not in done:
            done[key] = METHODS[name](a, **{k: (v if k not in late else int(k == "min_area")) for k, v in p.items()})
        lab = neurons._relabel(neurons.drop_thin(done[key], p.get("min_radius", 0)), p["min_area"])[y:y + n, x:x + n]
        out.append(neurons.match(neurons._relabel(lab, max(1, p.get("min_area", 1) // 3)), pts, sure))
    return out


def evaluate(cfg: dict, run) -> dict:
    img, lab, n = io.imread(cfg["image"]), labels(cfg["labels"]), cfg["size"]
    zone = {k: t["zone"] for k, t in cfg["tiles"].items()}
    out, table, chosen = {}, [], {}
    scale = neurons.contrast(img, neurons.valid_area(img, 40))
    extra = lambda name, s: {"scale": s} if name == "классический" else {}
    for name, fn in METHODS.items():
        grid = cfg["grid"][name]
        params = [dict(zip(grid, v)) | extra(name, scale) for v in product(*grid.values())]
        jobs = [(name, *crop(img, cfg["tiles"][k]["xy"], n), n, params, *lab[k]) for k in cfg["tune"]]
        with ProcessPoolExecutor(len(jobs)) as ex:
            rows = list(ex.map(_tune_tile, jobs))
        # среднее F1 по зонам: иначе мелкие клетки дорсального рога перевешивают редкие мотонейроны
        by = {z: [j for j, k in enumerate(cfg["tune"]) if zone[k] == z] for z in dict.fromkeys(zone[k] for k in cfg["tune"])}
        f1 = [float(np.mean([neurons.score([rows[j][i] for j in js])["f1"] for js in by.values()])) for i in range(len(params))]
        best = (max(f1), params[int(np.argmax(f1))])
        chosen[name] = best[1]
        res = {}
        for k, t in cfg["tiles"].items():
            m = on_tile(fn, img, t["xy"], n, best[1])
            res[k] = neurons.match(m, *lab[k])
            table.append({"method": name, "tile": k, "tuned_on": k in cfg["tune"], **res[k]})
            x, y = t["xy"]
            v = img[y:y + n, x:x + n].copy()
            cs, _ = cv2.findContours(cv2.morphologyEx(m.astype(np.uint16), cv2.MORPH_GRADIENT, np.ones((2, 2), np.uint8)).astype(bool).astype(np.uint8), cv2.RETR_LIST, cv2.CHAIN_APPROX_NONE)
            cv2.drawContours(v, cs, -1, (0, 230, 255), 1)
            for (px, py), sure in zip(*lab[k]):
                cv2.circle(v, (int(px), int(py)), 4, (0, 200, 0) if sure else (255, 160, 0), -1)
            io.imwrite(run / f"{'hsv' if name.startswith('HSV') else 'classic'}_{k}.jpg", v)
        test = [k for k in res if k not in cfg["tune"]]
        s = neurons.score([res[k] for k in test])
        out |= {f"{name} F1 (проверка)": s["f1"], f"{name} точность; полнота": f"{s['precision']:.2f}; {s['recall']:.2f} (n={s['n']})",
                f"{name} F1 (подбор)": best[0], f"{name} параметры": best[1]}
        for z in dict.fromkeys(zone.values()):
            r = neurons.score([res[k] for k in test if zone[k] == z])
            if r["n"]:
                out[f"{name} | {z}"] = f"F1 {r['f1']:.2f}, точность {r['precision']:.2f}, полнота {r['recall']:.2f} (n={r['n']})"
    io.write_json(run / "tiles.json", {"chosen": chosen, "tiles": table})
    # повторяемость: обе панорамы целиком, счёт в общей области
    other = io.imread(cfg["second"])
    r = neurons.register(neurons.shrink(other, 0.25), neurons.shrink(img, 0.25))
    t = r["matrix"].copy()
    t[:, 2] *= 4
    va, vb = (neurons.valid_area(q, 40) for q in (other, img))
    ab = cv2.warpAffine(va.astype(np.uint8), t, vb.shape[::-1], flags=cv2.INTER_NEAREST) > 0
    ba = cv2.warpAffine(vb.astype(np.uint8), cv2.invertAffineTransform(t), va.shape[::-1], flags=cv2.INTER_NEAREST) > 0
    scale2 = neurons.contrast(other, va)
    out["контраст панорам"] = f"{scale2:.0f} и {scale:.0f}"
    for name, fn in METHODS.items():
        pts = []
        for q, area, s in ((other, va & ba, scale2), (img, vb & ab, scale)):
            c, _ = neurons.centers(fn(q, **(chosen[name] | extra(name, s))))
            i = np.round(c).astype(int)
            pts.append(c[area[i[:, 1], i[:, 0]]])
        a, b = len(pts[0]), len(pts[1])
        out[f"{name} панорамы: число"] = f"{a} и {b}"
        from scipy.spatial import cKDTree
        moved = np.c_[pts[0], np.ones(a)] @ t.T
        d1, d2 = cKDTree(pts[1]).query(moved)[0], cKDTree(moved).query(pts[1])[0]
        out[f"{name} панорамы: нашлась пара ближе 25 px"] = f"{(d1 < 25).mean():.2f} и {(d2 < 25).mean():.2f}"
        out[f"{name} панорамы: расхождение"] = abs(a - b) / ((a + b) / 2)
    return out
