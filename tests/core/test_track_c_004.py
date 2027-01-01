"""Тесты Трека C (0.0.4): постнатальная кривая age_days, адаптивный outline, holdout='all' в v4 и калибровка v2."""
from __future__ import annotations

import json

import cv2
import numpy as np

from spinalatlas.core import atlas, evidence, level, outline, pipeline, sequence
from spinalatlas.core.paths import RESOURCES


def test_postnatal_age_curve_and_legacy_compat():
    """Плавная кривая age_days монотонно убывает от P0 до P180+, а legacy age (v1) побитово сохранён."""
    # Legacy v1
    old = level.age_params("young", v2=False)
    assert old == {"log_shift": 1.05, "log_sd": 0.3}

    # v2 без age_days: расширенный разброс young_v2
    v2_generic = level.age_params("young", v2=True)
    assert v2_generic["log_shift"] == 0.95
    assert v2_generic["log_sd"] == 0.48

    # v2 с точными днями P0..P180
    days = [0, 7, 14, 21, 28, 35, 90, 180, 365]
    shifts = [level.age_params("young", d, v2=True)["log_shift"] for d in days]
    assert shifts[0] == 1.35
    assert shifts[-2] == 0.0 and shifts[-1] == 0.0
    assert all(a > b for a, b in zip(shifts[:-2], shifts[1:-1]))
    # P35 должен быть ~0.67 (не 1.05, которое ранее ломало L5–L7!)
    p35 = level.age_params("young", 35, v2=True)
    assert 0.60 <= p35["log_shift"] <= 0.75
    assert p35["age_days"] == 35


def test_v2_calibration_and_seems_with_age_days():
    """v2 использует температуру iou_stretch_v2 (0.07488), а seems(age_days=35) не даёт ложного предупреждения 'adult'."""
    at = atlas.load()
    ref = {i: level.from_atlas(v) for i, v in at.items()}
    ids = list(ref)
    frac_ref = np.array([r["fraction"] for r in ref.values()])
    l5_idx = ids.index("L5_M")
    shape = np.zeros(len(ids))
    shape[l5_idx] = 1.0

    # Симулируем срез котёнка P35 в L5: log(GM/WM) на +0.67 выше взрослого L5_M
    gw_adult = float(level._gray_to_white([frac_ref[l5_idx]])[0])
    gw_p35 = gw_adult + 0.67
    frac_p35 = float(1.0 / (1.0 + np.exp(-gw_p35)))
    assert level.seems(shape, frac_p35, frac_ref, "young", age_days=35, v2=True) == "young"

    # В estimate_level v2 берёт iou_stretch_v2, v1 сохраняет iou_stretch
    q = dict(ref["L5_M"])
    sides = {"left": q, "right": q}
    lev_v1 = pipeline.estimate_level(sides, ref, {"measure": "iou_stretch", "min_mass": 0.5, "age": "young"}, v2=False)
    lev_v2 = pipeline.estimate_level(sides, ref, {"measure": "iou_stretch", "min_mass": 0.5, "age": "young", "age_days": 35}, v2=True)
    assert lev_v1["calibration"]["temperature"] == level.load_calibration("iou_stretch")["temperature"]
    assert lev_v2["calibration"]["temperature"] == level.load_calibration("iou_stretch_v2")["temperature"]
    assert lev_v2["extra"]["age"]["age_days"] == 35
    assert lev_v2["extra"]["age"]["log_shift"] == level.age_params("young", 35, v2=True)["log_shift"]


def test_adaptive_outline_handles_black_borders_and_neonatal_share():
    """Адаптивный outline.tissue устойчив к чёрным рамкам склейки, а possible(adaptive=True) допускает P0 долю 0.78."""
    # Светлый фон (220), чёрная рамка склейки по периметру (0), тёмная ткань по центру (80)
    img = np.full((300, 400, 3), 220, np.uint8)
    img[:20, :] = 0
    img[-20:, :] = 0
    img[:, :20] = 0
    img[:, -20:] = 0
    cv2.ellipse(img, (200, 150), (90, 65), 0, 0, 360, (70, 70, 70), -1)
    cord = outline.tissue(img, adaptive=True)
    assert cord.any()
    # Ткань должна выделиться в центре, а не схватить чёрную рамку по углам
    assert cord[150, 200] == 1
    assert cord[5, 5] == 0

    j_neo = {"share": 0.78, "far": 0.25, "same": 0.95, "solidity": 0.80}
    assert not outline.possible(j_neo, adaptive=False)
    assert outline.possible(j_neo, adaptive=True)
    assert outline.good(j_neo, adaptive=True)


def test_evidence_holdout_all_and_nested_v4_artifact():
    """holdout='all' использует всех 4 открытых субъектов (включая SPARC CatSpine5), не меняя legacy holdout=None."""
    with np.load(RESOURCES / "evidence" / "donors.npz", allow_pickle=False) as d:
        halves = np.unpackbits(d["halves"][:2], axis=-1, count=120).astype(bool)
        masks = np.unpackbits(d["masks"][:2], axis=-1, count=161).astype(bool)
        frac, ratio = d["fraction"][:2], d["ratio"][:2]
    legacy = evidence.profiles(halves, frac, ratio, masks, holdout=None)
    all_open = evidence.profiles(halves, frac, ratio, masks, holdout="all")
    assert all_open["base"].shape == (2, 33)
    np.testing.assert_allclose(all_open["base"].sum(1), 1.0)
    # Профили с CatSpine5 отличаются от legacy holdout=5, но оба валидны
    assert not np.allclose(legacy["learned"], all_open["learned"])

    v4_meta = json.loads((RESOURCES / "section" / "v4.json").read_text(encoding="utf-8"))
    assert v4_meta["production_evidence_holdout"] == "all"
    assert v4_meta["validation"]["protocol"] == "nested_loao"
    assert v4_meta["validation"]["loao"]["within_1"] >= 0.82
    assert v4_meta["validation"]["loao"]["ci90_coverage"] >= 0.85


def test_sequence_decode_distance_age_days_and_big_gap():
    """decode_distance принимает age_days (масштаб котёнка) и корректно смягчает переходы через разрывы > 8 мм."""
    m = sequence._model()
    obs = []
    # Блок 1: T2..T4, разрыв 25 мм, блок 2: L3..L5
    segs = [9, 10, 11, 23, 24, 25]
    dists = [0.0, 2.0, 4.0, 30.0, 32.0, 34.0]
    for s in segs:
        p = np.full(sequence.N_SEG, 0.002)
        p[s] = 0.85
        p /= p.sum()
        obs.append(sequence.Observation(
            profile=p,
            gray_mm2=float(np.exp(np.interp(m["centers"][s], m["grid"], m["log_gray"]))) * 1.4,
            white_mm2=float(np.exp(np.interp(m["centers"][s], m["grid"], m["log_white"]))) * 0.5,
            age_group="young",
            age_days=14,
        ))
    rows = sequence.decode_distance(dists, obs, age_group="young", age_days=14)
    assert rows[2]["gap"] and rows[3]["gap"]
    assert not rows[2]["support"] and not rows[3]["support"]
    # Несмотря на разрыв 26 мм, второй блок не должен быть зажат в грудной отдел
    l_idx = [sequence.CAT.index(r["joint"]) for r in rows[3:]]
    assert all(i >= 20 for i in l_idx), f"Второй блок после разрыва сместился слишком далеко: {[r['joint'] for r in rows]}"
