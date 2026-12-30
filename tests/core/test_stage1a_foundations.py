"""Тесты фундаментальных улучшений алгоритмов Этапа 1A (базовый пайплайн v2)."""
from __future__ import annotations

import json
import threading

import cv2
import numpy as np
import pytest
from scipy.optimize import linear_sum_assignment
from shapely.geometry import Polygon

from spinalatlas.core import align, atlas, level, nets, neurons, outline_net, pipeline, regions, register, segment
from spinalatlas.server import sources


def test_equal_segment_prior_removes_3_vs_2_plate_bias():
    at = atlas.load()
    ids = list(at)
    uniform_scores = np.ones(len(ids), float)
    # Старый вариант (без априора) даёт 3-позиционным сегментам в 1.5x больше веса
    p_old = level.probabilities(uniform_scores, 0.1)
    seg_old = level.by_segment(p_old, ids)
    assert seg_old["L4"] / seg_old["T5"] == pytest.approx(1.5, rel=1e-6)

    # Новый вариант (с равным априором сегментов) даёт строго одинаковый вес всем 33 сегментам
    p_new = level.probabilities(uniform_scores, 0.1, prior=level.segment_prior(ids))
    seg_new = level.by_segment(p_new, ids)
    assert seg_new["L4"] == pytest.approx(seg_new["T5"], rel=1e-6)
    assert seg_new["L4"] == pytest.approx(1.0 / len(seg_new), rel=1e-6)


def test_log_space_bilateral_fusion_downweights_damaged_half():
    ids = ["C5_R", "C5_M", "L4_R", "L4_M"]
    allowed = np.ones(4, bool)
    # Левая половина чистая и уверенно за L4; правая повреждена (высокая дистанция min_dist) и шумит на C5
    left = np.array([0.05, 0.05, 0.45, 0.45])
    right = np.array([0.42, 0.42, 0.08, 0.08])
    p, weights = level.fuse_sides({"left": left, "right": right}, allowed, min_dist={"left": 0.08, "right": 0.36})
    assert weights["left"] > 0.75 and weights["right"] < 0.25
    seg = level.by_segment(p, ids)
    assert seg["L4"] > seg["C5"]
    ag = level.bilateral_agreement({"left": left, "right": right}, ids, weights)
    assert ag["side_gap"] == 1 and 0.0 <= ag["overlap"] < 0.7


def test_unified_align_handles_large_tilt_up_to_35_deg():
    at = atlas.load()
    gm = at["L4_M"]["gray_matter"]
    m = np.zeros((500, 600), np.uint8)
    for s in (-1, 1):
        cv2.fillPoly(m, [np.round(np.array(gm.exterior.coords) * [s * 90, -90] + [300, 250]).astype(np.int32)], 1)
    rot = cv2.warpAffine(m, cv2.getRotationMatrix2D((300, 250), -27.0, 1), (600, 500), flags=cv2.INTER_NEAREST)
    tilt, sym = align.tilt_around_canal(rot, (300.0, 250.0), max_deg=35.0)
    assert tilt == pytest.approx(27.0, abs=1.5) and sym > 0.92
    same, ax_tilt, _ = align.symmetry_axis(rot, max_deg=35.0)
    assert ax_tilt == pytest.approx(27.0, abs=2.0) and same > 0.90


def test_transform_and_frame_exact_serialization_and_sources_projection(tmp_path):
    at = atlas.load()
    ra, rb = regions.load("L4_M"), regions.load("L4_C")
    ga, gb = regions.main_body(at["L4_M"]["gray_matter"], ra), regions.main_body(at["L4_C"]["gray_matter"], rb)
    t = register.fit(ga, gb, anchor_canal=True, version=2)
    t2 = register.Transform.from_dict(t.to_dict())
    grid = register._grid(ga)
    assert np.max(np.abs(t(grid) - t2(grid))) < 1e-5
    # Канал закреплён близко к (0, 0)
    assert np.linalg.norm(t(np.array([[0.0, 0.0]]))[0]) < 0.03

    fr = pipeline.Frame((220.0, 180.0), 6.5, "left", 0.4)
    fr2 = pipeline.Frame.from_dict(fr.to_dict())
    assert np.allclose(fr.to_image(grid), fr2.to_image(grid))

    # Проверяем, что Sources.on_map использует exact без переобучения RBF
    run = tmp_path / "run"
    run.mkdir()
    pts = np.array(ga.segmentize(0.05).exterior.coords)[:-1]
    exact_entry = {
        "points_atlas_mm": pts.round(4).tolist(),
        "points_image_px": fr.to_image(t(pts)).round(2).tolist(),
        "exact": {"transform": t.to_dict(), "frame": fr.to_dict()},
    }
    (run / "transforms.json").write_text(json.dumps({"L4_M_left": exact_entry, "L4_M_right": exact_entry}), encoding="utf-8")
    src = sources.Sources(tmp_path)
    ov = src.on_map(run, ["L4_M"], "кошка")
    assert ov["moved"] and ov["levels"]["L4_M"]


def test_nets_scale_conversion_local_norm_and_tile_merge():
    cp, sd, ma = nets.resolve_sizes({
        "um_per_px": 0.5,
        "cellpose_size": 45, "cellpose_size_um": 30.0,
        "stardist_size": 30, "stardist_size_um": 20.0,
        "min_area": 60, "min_area_um2": 25.0,
    })
    assert cp == pytest.approx(60.0) and sd == pytest.approx(40.0) and ma == 100

    # Две склейки одного среза с разным градиентом освещённости и тёмными полями после normalize_local близки по яркости
    base = np.full((240, 320, 3), 210, np.uint8)
    for y in range(60, 180, 24):
        for x in range(80, 240, 24):
            cv2.circle(base, (x, y), 6, (90, 80, 85), -1)
    grad = np.linspace(0.75, 1.15, 320, dtype=np.float32)[None, :, None]
    stitch_a = np.clip(base * grad, 0, 255).astype(np.uint8)
    stitch_b = np.clip(base * grad[:, ::-1, :] * 0.85, 0, 255).astype(np.uint8)
    stitch_b[:, :20] = 0  # чёрная полоса склейки
    valid_a, valid_b = neurons.valid_area(stitch_a, 8), neurons.valid_area(stitch_b, 8)
    na = nets.normalize_local(stitch_a, valid_a)
    nb = nets.normalize_local(stitch_b, valid_b)
    roi = np.s_[60:180, 80:240]
    assert abs(float(na[roi].mean()) - float(nb[roi].mean())) < 18.0

    # Дедупликация масок на границе тайлов
    canvas = np.zeros((200, 200), np.int32)
    t1 = np.zeros((140, 140), np.int32)
    cv2.circle(t1, (50, 50), 10, 1, -1)
    cv2.circle(t1, (105, 50), 10, 2, -1)  # вне зоны [0..100)
    nets._merge_tile_masks(canvas, t1, 0, 0, 0, 100, 0, 100, 200, 200)
    assert int(canvas.max()) == 1
    t2 = np.zeros((140, 140), np.int32)
    cv2.circle(t2, (45, 50), 10, 1, -1)  # центр в x=60+45=105, внутри [100..200)
    nets._merge_tile_masks(canvas, t2, 0, 60, 0, 100, 100, 200, 200, 200)
    assert int(canvas.max()) == 2


def test_segment_neun_cloud_relative_invariant_to_glass_margins():
    # Облако клеток в центре 1000x800 и то же облако на панораме с огромными полями 3000x2400
    at = atlas.load()
    gm = at["L4_M"]["gray_matter"]
    rng = np.random.default_rng(5)
    pts = []
    minx, miny, maxx, maxy = gm.bounds
    while len(pts) < 350:
        x = rng.uniform(minx, maxx)
        y = rng.uniform(miny, maxy)
        if gm.contains(Polygon([(x - 0.01, y - 0.01), (x + 0.01, y - 0.01), (x + 0.01, y + 0.01), (x - 0.01, y + 0.01)]).centroid):
            pts.append((x, y))
            pts.append((-x, y))
    pts = np.array(pts, float)
    tight = np.c_[pts[:, 0] * 120 + 500, -pts[:, 1] * 120 + 400]
    padded = tight + [1000, 800]
    r_tight = segment.neun(tight, (800, 1000), cloud_relative=True)
    r_pad = segment.neun(padded, (2400, 3000), cloud_relative=True)
    area_tight = r_tight["gm"].sum() / (r_tight["scale"] ** 2)
    area_pad = r_pad["gm"].sum() / (r_pad["scale"] ** 2)
    assert abs(area_tight - area_pad) / max(area_tight, area_pad) < 0.15


def test_neurons_pairs_sparse_matches_dense_exact():
    rng = np.random.default_rng(3)
    c = rng.uniform(0, 400, (120, 2))
    pts = np.vstack([c[:80] + rng.normal(0, 5.0, (80, 2)), rng.uniform(0, 400, (50, 2))])
    sure = rng.random(len(pts)) > 0.25
    tol = 15.0
    # Плотный эталон
    d = np.linalg.norm(c[:, None] - pts[None], axis=2)
    ok = d <= tol
    di, dj = linear_sum_assignment(np.where(ok, d - 1e3 - 1e3 * sure[None], 0.0))
    good = ok[di, dj]
    di, dj = di[good], dj[good]
    # Разреженный cKDTree
    si, sj = neurons.pairs(c, pts, sure, tol)
    assert len(si) == len(di)
    assert int(sure[sj].sum()) == int(sure[dj].sum())
    assert float(np.linalg.norm(c[si] - pts[sj], axis=1).sum()) == pytest.approx(float(np.linalg.norm(c[di] - pts[dj], axis=1).sum()), abs=1e-6)


def test_outline_net_thread_safe():
    img = np.full((128, 128, 3), 200, np.uint8)
    errs = []
    def run():
        try:
            outline_net.find(img)
        except Exception as e:
            errs.append(e)
    ts = [threading.Thread(target=run) for _ in range(2)]
    for t in ts:
        t.start()
    for t in ts:
        t.join()
    assert not errs
