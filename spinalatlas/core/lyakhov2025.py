"""Повторение опыта Ляховецкого и др., 2025: сегменты L1-L7 атласа Рекседа узнаются по атласу 2022 года."""
from __future__ import annotations

import cv2
import numpy as np
from shapely.geometry import Polygon, box

from . import atlas, io, level

SEG = [f"L{i}" for i in range(1, 8)]


def outline(xy: np.ndarray, px: int = 20) -> Polygon:
    """Внешний контур фигуры. Контуры в PDF слегка самопересекаются, и buffer(0) теряет их части, поэтому заливка."""
    o = xy.min(0) - 1
    m = np.zeros(np.ceil((xy.max(0) - o + 1) * px).astype(int)[::-1], np.uint8)
    cv2.fillPoly(m, [np.round((xy - o) * px).astype(np.int32)], 1)
    m = cv2.morphologyEx(m, cv2.MORPH_CLOSE, np.ones((5, 5), np.uint8))
    cs, _ = cv2.findContours(m, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)
    p = Polygon(max(cs, key=cv2.contourArea)[:, 0] / px + o)
    if p.area < 0.98 * m.sum() / px ** 2:
        raise ValueError("контур потерял часть фигуры")
    return p


def silhouettes(pdf: str) -> dict[str, dict[str, Polygon]]:
    """Силуэты с рис. 1c. Начало координат: медиальный край и белая линия через центр канала."""
    import pymupdf  # только для повторения опыта, установка spinalatlas[build]
    page = pymupdf.open(io.resolve(pdf))[3]
    draws = page.get_drawings()
    fills = [d for d in draws if d["type"] == "f" and d["rect"].y0 > 300 and d["rect"].height > 30]
    lines = [d["rect"] for d in draws if d["type"] == "s" and d["rect"].y0 > 300 and d["rect"].height < 1 and d["rect"].width > 15]
    out = {}
    for name, lo, hi in (("veshchitskii2022", 300, 400), ("rexed1954", 400, 500)):
        row = sorted((d for d in fills if lo < d["rect"].y0 < hi), key=lambda d: d["rect"].x0)
        if len(row) != 7:
            raise ValueError(f"{name}: силуэтов {len(row)}, ожидалось 7")
        out[name] = {}
        for seg, d in zip(SEG, row):
            r = d["rect"]
            y0 = [q.y0 for q in lines if r.y0 < q.y0 < r.y1 and q.x0 < r.x1 and q.x1 > r.x0]
            if not y0:
                raise ValueError(f"{name} {seg}: не найдена линия канала")
            pts = []
            for it in d["items"]:
                if it[0] == "l":
                    pts += [it[1], it[2]]
                elif it[0] == "c":
                    t = np.linspace(0, 1, 12)[:, None]
                    a, b, c, e = (np.array(q) for q in it[1:5])
                    pts += list((1 - t) ** 3 * a + 3 * (1 - t) ** 2 * t * b + 3 * (1 - t) * t ** 2 * c + t ** 3 * e)
            xy = np.array([tuple(p) for p in pts])
            out[name][seg] = outline(np.c_[xy[:, 0] - r.x0, y0[0] - xy[:, 1]])
    return out


def halves(p: Polygon) -> list[Polygon]:
    p = Polygon(np.array(p.exterior.coords) / np.sqrt(p.area))
    parts = [p.intersection(box(-9, 0, 9, 9)), p.intersection(box(-9, -9, 9, 0))]
    return [max(getattr(q, "geoms", [q]), key=lambda g: g.area) for q in parts]


def mask(p: Polygon, px: int = 300) -> np.ndarray:
    m = np.zeros((px * 4, px * 4), np.uint8)
    cv2.fillPoly(m, [np.round(np.array(p.exterior.coords) * px + [px, 2 * px]).astype(np.int32)], 1)
    return m


def hu_all(a: Polygon, b: Polygon) -> float:
    q = []
    for p in (a, b):
        h = cv2.HuMoments(cv2.moments(mask(p), True)).ravel()
        q.append(np.sign(h) * np.log10(np.abs(h) + 1e-30))
    return float(np.abs(1 / q[0] - 1 / q[1]).sum())


def hu_opencv(a: Polygon, b: Polygon) -> float:
    c = [np.array(p.exterior.coords, np.float32)[:, None] for p in (a, b)]
    return cv2.matchShapes(c[0], c[1], cv2.CONTOURS_MATCH_I1, 0)


def r_phi(p: Polygon, dorsal: bool) -> np.ndarray:
    """Расстояние от канала до самой дальней точки серого вещества под каждым углом, 1-89 градусов."""
    y, x = np.nonzero(mask(p))
    x, y = x - 300 + 0.0, (y - 600 + 0.0) * (1 if dorsal else -1)
    ang = np.degrees(np.arctan2(y, x)).round().astype(int)
    r = np.hypot(x, y)
    return np.array([r[ang == k].max(initial=0) for k in range(1, 90)])


def r_phi_distance(a: Polygon, b: Polygon, dorsal: bool) -> float:
    return 1 - float(np.corrcoef(r_phi(a, dorsal), r_phi(b, dorsal))[0, 1])


METRICS = {"hu_all": lambda a, b, d: hu_all(a, b), "hu_opencv": lambda a, b, d: hu_opencv(a, b), "r_phi": r_phi_distance}


def compare(test: dict[str, Polygon], ref: dict[str, list[Polygon]], metric: str) -> np.ndarray:
    """Среднее по срезам эталонного сегмента и по двум частям, как в статье."""
    t, r = {k: halves(v) for k, v in test.items()}, {k: [halves(p) for p in v] for k, v in ref.items()}
    f = METRICS[metric]
    return np.array([[np.mean([f(t[i][k], p[k], k == 0) for p in r[j] for k in (0, 1)]) for j in r] for i in t])


def same_animal(ref: dict[str, list[Polygon]]) -> dict[str, np.ndarray]:
    """Жаккар и расстояние между контурами в мм: срезы одного животного, совмещённые по каналу."""
    from shapely import points
    jac, c2c = np.zeros((7, 7)), np.zeros((7, 7))
    for i, a in enumerate(ref.values()):
        for j, b in enumerate(ref.values()):
            jac[i, j] = np.mean([p.intersection(q).area / p.union(q).area for p in a for q in b])
            c2c[i, j] = np.mean([np.mean([p.exterior.distance(s) for s in points(np.array(q.exterior.segmentize(0.1).coords))]) for p in a for q in b])
    return {"jaccard": jac, "c2c_mm": c2c}


def evaluate(cfg: dict, run) -> dict:
    fig = silhouettes(cfg["paper"])
    at = atlas.load()
    ours = {s: [v["gray_matter"] for v in at.values() if v["segment"] == s] for s in SEG}
    single = {s: [p] for s, p in fig["veshchitskii2022"].items()}
    out, tables = {}, {}
    for m in METRICS:
        for name, ref in (("fig1c", single), ("atlas", ours)):
            d = compare(fig["rexed1954"], ref, m)
            best = d.argmin(1)
            out[f"{m}_{name}_correct"] = int((best == np.arange(7)).sum())
            out[f"{m}_{name}_within1"] = int((np.abs(best - np.arange(7)) <= 1).sum())
            out[f"{m}_{name}_answers"] = " ".join(SEG[k] for k in best)
            tables[f"{m}_{name}"] = d.round(4).tolist()
    feats = {k: level.from_atlas(v) for k, v in at.items()}
    q = [level.from_polygon(p) for p in fig["rexed1954"].values()]
    d = level.distance(q, list(feats.values()), "iou_shape")
    ids = np.array(list(feats))
    segs = np.array([i.split("_")[0] for i in ids])
    lum = np.isin(segs, SEG)
    for name, keep in (("L1-L7", lum), ("all33", np.ones(len(ids), bool))):
        best = segs[keep][d[:, keep].argmin(1)]
        n = lambda s: atlas.SEGMENTS.index(s)
        out[f"iou_shape_{name}_correct"] = int((best == np.array(SEG)).sum())
        out[f"iou_shape_{name}_within1"] = int(sum(abs(n(b) - n(s)) <= 1 for b, s in zip(best, SEG)))
        out[f"iou_shape_{name}_answers"] = " ".join(best)
    for k, v in same_animal(ours).items():
        tables[k] = v.round(4).tolist()
        far = np.unravel_index((v.argmin() if k == "jaccard" else v.argmax()), v.shape)
        out[f"{k}_most_different"] = "-".join(sorted(SEG[i] for i in far))
    io.write_json(run / "tables.json", {"rows": "Рексед L1-L7", "columns": "атлас 2022, L1-L7", **tables})
    return out
