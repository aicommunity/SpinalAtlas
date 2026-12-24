"""Сравнение детекторов нейронов на размеченных фрагментах и повторяемость на двух панорамах одного среза."""
from __future__ import annotations

import csv
import json
from concurrent.futures import ProcessPoolExecutor
from itertools import product

import cv2
import numpy as np

from . import io, neurons

METHODS = {"HSV 2015": neurons.detect_hsv, "классический": neurons.detect_classic}
MARGIN = 150  # запас вокруг фрагмента, чтобы фон и края считались одинаково


def labels(cfg: dict) -> dict[str, tuple[np.ndarray, np.ndarray]]:
    """Разметка по фрагментам, в пикселях фрагмента: таблица CSV или points.json, который сохраняет веб-интерфейс."""
    path, out = cfg["labels"], {}
    if str(path).endswith(".json"):
        every = json.loads(io.resolve(path).read_text(encoding="utf-8"))["points"]
        for name, t in cfg["tiles"].items():
            x, y = t["xy"]
            q = [(p["x"] - x, p["y"] - y, int(p["sure"])) for p in every if 0 <= p["x"] - x < cfg["size"] and 0 <= p["y"] - y < cfg["size"]]
            if q:
                out[name] = q
        return {k: (np.array(v, float)[:, :2], np.array(v)[:, 2] > 0) for k, v in out.items()}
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
    img, lab, n = io.imread(cfg["image"]), labels(cfg), cfg["size"]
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


NETS = {"Cellpose-SAM": "cellpose", "StarDist": "stardist"}


def evaluate_nets(cfg: dict, run) -> dict:
    """Готовые маски сетей (tools/nets_infer.py) на тех же фрагментах и по тем же правилам, что и остальные методы."""
    lab, n = labels(cfg), cfg["size"]
    zone = {k: t["zone"] for k, t in cfg["tiles"].items()}
    img, other = io.imread(cfg["image"]), io.imread(cfg["second"])
    r = neurons.register(neurons.shrink(other, 0.25), neurons.shrink(img, 0.25))
    t = r["matrix"].copy()
    t[:, 2] *= 4
    va, vb = (neurons.valid_area(q, 40) for q in (other, img))
    ab = cv2.warpAffine(va.astype(np.uint8), t, vb.shape[::-1], flags=cv2.INTER_NEAREST) > 0
    ba = cv2.warpAffine(vb.astype(np.uint8), cv2.invertAffineTransform(t), va.shape[::-1], flags=cv2.INTER_NEAREST) > 0
    out, table = {}, {}
    for name, f in NETS.items():
        masks = np.load(io.resolve(cfg["masks"]) / f"{f}_ps.npz")
        res = {}
        for key in masks.files:
            m = masks[key].astype(np.int32)
            for area in (1, 60, 120):
                q = {}
                for k, tile in cfg["tiles"].items():
                    x, y = tile["xy"]
                    a = m[max(0, y - 80):y + n + 80, max(0, x - 80):x + n + 80]
                    a = neurons._relabel(a, area)[min(80, y):min(80, y) + n, min(80, x):min(80, x) + n]
                    q[k] = neurons.match(neurons._relabel(a, max(1, area // 3)), *lab[k])
                res[key, area] = q
        zs = dict.fromkeys(zone[k] for k in cfg["tune"])
        f1 = lambda q: float(np.mean([neurons.score([q[k] for k in cfg["tune"] if zone[k] == z])["f1"] for z in zs]))
        best = max(res, key=lambda k: f1(res[k]))
        q = res[best]
        table[name] = {"chosen": f"{best[0]};min_area={best[1]}", "tiles": q}
        test = [k for k in q if k not in cfg["tune"]]
        s = neurons.score([q[k] for k in test])
        out |= {f"{name} F1 (проверка)": s["f1"], f"{name} точность; полнота": f"{s['precision']:.2f}; {s['recall']:.2f} (n={s['n']})",
                f"{name} F1 (подбор)": f1(q), f"{name} настройки": table[name]["chosen"]}
        for z in dict.fromkeys(zone.values()):
            v = neurons.score([q[k] for k in test if zone[k] == z])
            if v["n"]:
                out[f"{name} | {z}"] = f"F1 {v['f1']:.2f}, точность {v['precision']:.2f}, полнота {v['recall']:.2f} (n={v['n']})"
        cnt = []
        for file, area in ((f"{f}_ice.npz", va & ba), (f"{f}_ps.npz", vb & ab)):
            c, size = neurons.centers(neurons._relabel(np.load(io.resolve(cfg["masks"]) / file)[best[0]].astype(np.int32), best[1]))
            i = np.round(c).astype(int)
            cnt.append(int(area[i[:, 1], i[:, 0]].sum()))
        out[f"{name} панорамы: число"] = f"{cnt[0]} и {cnt[1]}"
        out[f"{name} панорамы: расхождение"] = abs(cnt[0] - cnt[1]) / (sum(cnt) / 2)
        m = masks[best[0]].astype(np.int32)
        for k, tile in cfg["tiles"].items():
            x, y = tile["xy"]
            v, b = img[y:y + n, x:x + n].copy(), m[y:y + n, x:x + n]
            edge = (b != np.roll(b, 1, 0)) | (b != np.roll(b, 1, 1))
            v[edge] = (0, 230, 255)
            for (px, py), sure in zip(*lab[k]):
                cv2.circle(v, (int(px), int(py)), 4, (0, 200, 0) if sure else (255, 160, 0), -1)
            io.imwrite(run / f"{f}_{k}.jpg", v)
    io.write_json(run / "tiles.json", table)
    return out


def tile_scores(lab_full: np.ndarray, cfg: dict, lab: dict, keys) -> dict:
    n, out = cfg["size"], {}
    for k in keys:
        x, y = cfg["tiles"][k]["xy"]
        out[k] = neurons.match(neurons._relabel(lab_full[y:y + n, x:x + n], 20), *lab[k])
    return out


def evaluate_combined(cfg: dict, run) -> dict:
    """Cellpose + StarDist. Настройки выбираются на подборочных фрагментах по среднему F1 зон."""
    lab, n = labels(cfg), cfg["size"]
    zone = {k: t["zone"] for k, t in cfg["tiles"].items()}
    img = io.imread(cfg["image"])
    dark, scale = neurons.darkness(img), neurons.contrast(img, neurons.valid_area(img, 40))
    load = lambda f: {k: v.astype(np.int32) for k, v in np.load(io.resolve(cfg["masks"]) / f).items()}
    cp, sd = load("cellpose_ps.npz"), load("stardist_ps.npz")

    def crops(m, k):
        x, y = cfg["tiles"][k]["xy"]
        w = np.s_[max(0, y - 120):y + n + 120, max(0, x - 120):x + n + 120]
        return m[w], (y - w[0].start, x - w[1].start)

    def scored(c, s, md, ov, keys):
        out = {}
        for k in keys:
            (a, (dy, dx)), (b, _), (d, _) = crops(cp[c], k), crops(sd[s], k), crops(dark, k)
            m, _ = neurons.combine(neurons._relabel(a, 60), neurons._relabel(b, 60), d, scale, md, ov)
            out[k] = neurons.match(neurons._relabel(m[dy:dy + n, dx:dx + n], 20), *lab[k])
        return out

    def macro(q):
        zs = dict.fromkeys(zone[k] for k in q)
        return float(np.mean([neurons.score([q[k] for k in q if zone[k] == z])["f1"] for z in zs]))

    grid = list(product(cp, sd, cfg["min_dark"], cfg["overlap"]))
    best = max(grid, key=lambda g: macro(scored(*g, cfg["tune"])))
    test = [k for k in cfg["tiles"] if k not in cfg["tune"]]
    q = scored(*best, test)
    s = neurons.score(list(q.values()))
    out = {"настройки": " | ".join(map(str, best)), "F1 (подбор)": macro(scored(*best, cfg["tune"])), "F1 (проверка)": s["f1"],
           "точность; полнота": f"{s['precision']:.2f}; {s['recall']:.2f} (n={s['n']})"}
    for z in dict.fromkeys(zone[k] for k in test):
        v = neurons.score([q[k] for k in test if zone[k] == z])
        out[z] = f"F1 {v['f1']:.2f}, точность {v['precision']:.2f}, полнота {v['recall']:.2f} (n={v['n']})"
        out[f"F1 {z}"] = v["f1"]
    m, src = neurons.combine(neurons._relabel(cp[best[0]], 60), neurons._relabel(sd[best[1]], 60), dark, scale, *best[2:])
    out["клеток на панораме"] = int(m.max())
    out["из них добавил StarDist"] = int(src.sum())
    np.savez_compressed(io.resolve(cfg["masks"]) / "combined_ps.npz", labels=m.astype(np.uint16), source=src)
    io.write_json(run / "tiles.json", {"chosen": best, "tiles": q})
    return out
