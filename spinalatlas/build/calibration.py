"""Калибровка сегмента: насколько можно верить сходству с атласом. В пакет попадают только полученные числа.

    python -m spinalatlas.build.calibration rexed  <Lyakhovetskii2025.pdf>   мера iou_shape, семь силуэтов Рекседа с рис. 1c статьи
    python -m spinalatlas.build.calibration harnie <harnie.yaml>              мера iou_stretch, сечения трёхмерной модели другой кошки
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np

from ..core import atlas, io, level
from ..core.paths import RESOURCES

OUT = RESOURCES / "calibration" / "level.json"
REXED = "Семь силуэтов L1-L7 атласа Рекседа 1954 с рис. 1c, doi:10.31857/S0869813925060101"
HARNIE = "Сечения C3-S2 трёхмерной модели одной кошки, Harnie и др., doi:10.5281/zenodo.15333383, CC BY 4.0"


def rexed(paper: str) -> dict:
    from ..core import lyakhov2025
    ref = {i: level.from_atlas(v) for i, v in atlas.load().items()}
    rex = lyakhov2025.silhouettes(Path(paper).resolve())["rexed1954"]
    return level.calibrate([level.from_polygon(p) for p in rex.values()], list(rex), ref, ("iou_shape",))


def other_cat(config: str) -> dict:
    """Программа обещает «сегмент плюс-минус один», по этому обещанию и подбирается температура: чтобы проценты сбывались.

    Соседние сечения почти одинаковы, поэтому проверка вне подбора — по целому сегменту, а не по одному сечению.
    """
    from ..core import harnie
    sides, truth, _ = harnie.queries(io.load_config(config))
    at = atlas.load()
    idx = np.array([atlas.SEGMENTS.index(i.split("_")[0]) for i in at])
    d = level.distance([h for q in sides for h in q.values()], [level.from_atlas(v) for v in at.values()], "iou_stretch")
    d /= np.median(d, 1, keepdims=True)  # как в level.scores
    grid, seg = np.geomspace(0.02, 0.4, 60), []
    for t in grid:
        p = np.stack([level.probabilities(v, t) for v in d])
        seg.append(np.stack([(p[::2] + p[1::2])[:, idx == k].sum(1) / 2 for k in range(len(atlas.SEGMENTS))], 1))
    seg = np.stack(seg)  # температура × сечение × сегмент
    near = lambda k: np.take_along_axis(np.pad(seg, ((0, 0), (0, 0), (1, 1))), k[..., None] + np.arange(3), 2).sum(2)
    best = seg.argmax(2)
    promised, kept = near(best), np.abs(best - truth) <= 1
    ll = np.log(np.where(kept, promised, 1 - promised) + 1e-9)
    own, close = np.take_along_axis(seg, np.broadcast_to(truth[None, :, None], (len(grid), len(truth), 1)), 2)[..., 0], near(np.broadcast_to(truth, best.shape))
    held = [(ll[:, truth != s].sum(1).argmax(), truth == s) for s in np.unique(truth)]
    t = int(ll.sum(1).argmax())
    return {"temperature": float(grid[t]), "promised_within_1": float(promised[t].mean()), "kept_within_1": float(kept[t].mean()),
            "held_out_true_segment": [float(own[k, m].mean()) for k, m in held], "held_out_within_1": [float(close[k, m].mean()) for k, m in held],
            "source": HARNIE, "sections": len(truth)}


def other_cat_v2() -> dict:
    """Калибровка температуры iou_stretch для конвейера map_version=2 (segment_prior + log fuse_sides).

    Воспроизводимо считается прямо по открытым сечениям Harnie (subject=1) из resources/evidence/donors.npz.
    """
    at = atlas.load()
    ids = list(at)
    idx = np.array([atlas.SEGMENTS.index(i.split("_")[0]) for i in ids])
    prior = level.segment_prior(ids)
    allowed = np.ones(len(ids), bool)
    with np.load(RESOURCES / "evidence" / "donors.npz", allow_pickle=False) as d:
        m = d["subject"] == 1
        halves = np.unpackbits(d["halves"][m], axis=-1, count=level.W).astype(bool)
        truth = d["label"][m].astype(int)
    raw_d = level.distance([{"shape": h} for h in halves.reshape(-1, level.H, level.W)], [level.from_atlas(v) for v in at.values()], "iou_stretch")
    sc = raw_d / np.median(raw_d, 1, keepdims=True)
    min_d = raw_d.min(1)
    grid, seg = np.geomspace(0.02, 0.4, 60), []
    for t in grid:
        p = np.stack([level.probabilities(v, t, prior=prior) for v in sc])
        rows = []
        for i in range(len(truth)):
            fused, _ = level.fuse_sides({"left": p[2 * i], "right": p[2 * i + 1]}, allowed,
                                        {"left": float(min_d[2 * i]), "right": float(min_d[2 * i + 1])})
            rows.append([fused[idx == k].sum() for k in range(len(atlas.SEGMENTS))])
        seg.append(np.asarray(rows))
    seg = np.stack(seg)
    near = lambda k: np.take_along_axis(np.pad(seg, ((0, 0), (0, 0), (1, 1))), k[..., None] + np.arange(3), 2).sum(2)
    best = seg.argmax(2)
    promised, kept = near(best), np.abs(best - truth) <= 1
    ll = np.log(np.where(kept, promised, 1 - promised) + 1e-9)
    own = np.take_along_axis(seg, np.broadcast_to(truth[None, :, None], (len(grid), len(truth), 1)), 2)[..., 0]
    close = near(np.broadcast_to(truth, best.shape))
    held = [(ll[:, truth != s].sum(1).argmax(), truth == s) for s in np.unique(truth)]
    t = int(ll.sum(1).argmax())
    return {"temperature": float(grid[t]), "promised_within_1": float(promised[t].mean()), "kept_within_1": float(kept[t].mean()),
            "held_out_true_segment": [float(own[k, m_].mean()) for k, m_ in held],
            "held_out_within_1": [float(close[k, m_].mean()) for k, m_ in held],
            "source": HARNIE + " (map_version=2: segment_prior + log fuse_sides)", "sections": int(len(truth))}


def main() -> None:
    io.utf8_console()
    known = json.loads(OUT.read_text(encoding="utf-8")) if OUT.exists() else {"source": REXED}
    mode = sys.argv[1]
    if mode == "harnie-v2":
        known["iou_stretch_v2"] = cal = other_cat_v2()
    else:
        known["iou_shape" if mode == "rexed" else "iou_stretch"] = cal = {"rexed": rexed, "harnie": other_cat}[mode](sys.argv[2])
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(known, ensure_ascii=False, indent=1), encoding="utf-8")
    print(OUT, cal["temperature"])


if __name__ == "__main__":
    main()
