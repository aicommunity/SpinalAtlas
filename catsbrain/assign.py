"""Отнесение нейронов к пластинам и проверка на панелях NeuN атласа, где пластина каждой клетки известна из схемы."""
from __future__ import annotations

import cv2
import numpy as np
import shapely
from shapely.affinity import translate

from . import atlas, io, neurons, regions, register

A1 = regions.A1


def label_points(regs: list[dict], pts: np.ndarray) -> list[str]:
    """Имя области под каждой точкой; пусто, если точка вне областей. Меньшая область важнее."""
    out = np.full(len(pts), "", object)
    for r in sorted(regs, key=lambda r: -r["polygon"].area):
        shapely.prepare(r["polygon"])
        out[shapely.contains_xy(r["polygon"], pts[:, 0], pts[:, 1])] = r["name"]
    return list(out)


def panel_neurons(page: np.ndarray, pos: dict, up: int = 4) -> tuple[np.ndarray, float]:
    """Нейроны панели NeuN в координатах схемы, мм. Масштаб панели и схемы одинаков, сдвиг находится по контуру."""
    y0 = 1075
    p = page[y0:1895, 60:760]
    dark = 255 - p.astype(np.float32)
    # Плотность клеток против серого вещества схемы: сдвиг с наибольшим совпадением
    cells = cv2.GaussianBlur((dark > 90).astype(np.float32), (0, 0), 6)
    gm = np.zeros((900, 700), np.float32)
    k = pos["mm_per_px"]
    ring = np.array(pos["gray_matter"].exterior.coords) / k
    cv2.fillPoly(gm, [np.round(np.c_[pos["mid_px"] - 60 - ring[:, 0], pos["zero_px"] - 130 - ring[:, 1] + 20]).astype(np.int32)], 1)
    f = cells / cells.max() - 0.12
    pad = cv2.copyMakeBorder(f, 100, 100, 60, 60, cv2.BORDER_CONSTANT, value=-0.12)
    ys, xs = np.where(gm > 0)
    t = gm[ys.min():ys.max() + 1, xs.min():xs.max() + 1]
    r = cv2.matchTemplate(pad, t, cv2.TM_CCORR)
    # панель почти не сдвинута по горизонтали относительно схемы
    cx = xs.min() + 60
    r[:, :max(0, cx - 25)], r[:, cx + 26:] = -1e9, -1e9
    _, _, _, (bx, by) = cv2.minMaxLoc(r)
    dx, dy = bx - 60 - xs.min(), by - 100 - ys.min()
    big = cv2.resize(p, None, fx=up, fy=up, interpolation=cv2.INTER_CUBIC)
    m = cv2.GaussianBlur(big, (0, 0), 1.5) < 140
    lab = neurons._relabel(cv2.connectedComponents(cv2.morphologyEx(m.astype(np.uint8), cv2.MORPH_OPEN, np.ones((5, 5), np.uint8)))[1], 40)
    c, _ = neurons.centers(lab)
    c = (c + 0.5) / up - 0.5
    xy = np.c_[pos["mid_px"] - 60 + dx - c[:, 0], pos["zero_px"] - 130 + 20 + dy - c[:, 1]] * k
    inside = shapely.contains_xy(pos["gray_matter"].buffer(0.02), xy[:, 0], xy[:, 1])
    return xy[inside], float(inside.mean())


def evaluate(cfg: dict, run) -> dict:
    from .evalreg import TRACED, region_of
    at = atlas.load("atlas")
    pages = {p.id: p.image for p in atlas.plates("data/atlas2022")}
    ok1, ok2, soft, rows, view = [], [], [], [], []
    names: dict[str, list] = {}
    whole: dict[str, list] = {}
    ids = [i for i in at if regions.load(i)]
    for i, pid in enumerate(ids):
        pts, share = panel_neurons(pages[pid], at[pid])
        truth_regs = regions.load(pid)
        truth = label_points(truth_regs, pts)
        body = regions.main_body(at[pid]["gray_matter"], truth_regs)
        votes = []
        for j in (i - 1, i + 1):  # пластины переносятся с соседних позиций, собственная схема — только ответ
            if 0 <= j < len(ids):
                main = pid in TRACED and ids[j] in TRACED  # критерий задан на L3-L6, остальное сообщается отдельно
                src = regions.load(ids[j])
                t = register.fit(regions.main_body(at[ids[j]]["gray_matter"], src), body)
                got = label_points(regions.warp(src, t), pts)
                if main:
                    votes.append(got)
                for a, b in zip(truth, got):
                    if a and a != "?" and b and b != "?":
                        whole.setdefault(region_of(pid), []).append((A1[a] == A1[b], a == b))
                        if not main:
                            continue
                        ok1.append(A1[a] == A1[b])
                        ok2.append(a == b)
                        names.setdefault(a, []).append(a == b)
                rows.append({"position": pid, "from": ids[j], "main": main, "neurons": len(pts), "inside_share": share})
        if len(votes) == 2:
            for a, b, c in zip(truth, *votes):
                if a and a != "?" and b == c and b not in ("", "?"):
                    soft.append(a == b)
        y = pages[pid][1075:1895, 60:760]
        v = cv2.cvtColor(y, cv2.COLOR_GRAY2BGR)
        rows[-1]["offset_checked"] = True
        view.append((pid, v, pts))
    io.write_json(run / "positions.json", rows)
    both = len(soft)
    out = {"нейронов (сумма по переносам)": len(ok1), "доля клеток внутри серого вещества, худшая": min(r["inside_share"] for r in rows if r["main"]),
           "A1 точность": float(np.mean(ok1)), "A2-A3 точность": float(np.mean(ok2)),
           "A2-A3, когда два соседа согласны": f"{np.mean(soft):.2f} (n={both})"}
    for d, v in whole.items():
        a, b = np.mean(v, axis=0)
        out[f"весь атлас, {d}: A1; A2-A3"] = f"{a:.2f}; {b:.2f} (n={len(v)})"
    out["весь атлас, доля клеток внутри, худшая"] = min((r["inside_share"], r["position"]) for r in rows)
    for k in regions.ORDER:
        if k in names:
            out[f"{k}"] = f"{np.mean(names[k]):.2f} (n={len(names[k])})"
    return out
