"""Тесты Step 4 (0.0.5): GM-only морфометрия, модель v4_gm для NeuN, серия и outline_drawn."""
from __future__ import annotations

import ast
import json
from pathlib import Path

import numpy as np
import pytest

from spinalatlas.build import section_v4
from spinalatlas.core import io, level, morphology, pipeline_neun, sequence, synthetic
from spinalatlas.core.paths import RESOURCES
from spinalatlas.core.section_research import v4
from spinalatlas.core.segments import CAT


def test_gm_only_features_and_predict_gm_loao():
    with np.load(RESOURCES / "evidence" / "donors.npz", allow_pickle=False) as d:
        halves = np.unpackbits(d["halves"][[10, 100, 200, 300]], axis=-1, count=level.W).astype(bool)
        gm = np.unpackbits(d["masks"][[10, 100, 200, 300]], axis=-1, count=morphology.SIDE).astype(bool)[:, 0]

    f23 = morphology.gm_only_features(gm)
    assert f23.shape == (4, len(morphology.GM_ONLY_NAMES))
    assert np.isfinite(f23).all()

    out = v4.predict_gm(halves, gm)
    assert out["probs"].shape == (4, len(CAT))
    np.testing.assert_allclose(out["probs"].sum(1), 1.0, atol=1e-6)
    np.testing.assert_allclose(out["region_weights"].sum(1), 1.0, atol=1e-6)
    assert np.all((0 <= out["interval"][:, 0]) & (out["interval"][:, 0] <= out["interval"][:, 1]) & (out["interval"][:, 1] < len(CAT)))

    # Независимость от размера пакета (batch invariance)
    for i in range(4):
        one = v4.predict_gm(halves[i : i + 1], gm[i : i + 1])
        np.testing.assert_allclose(one["probs"][0], out["probs"][i], atol=1e-10)
        assert one["segment"][0] == out["segment"][i]

    # Holdout LOAO для всех открытых животных (1, 3, 5)
    for ho in (1, 3, 5):
        h_out = v4.predict_gm(halves[:1], gm[:1], holdout=ho)
        assert h_out["probs"].sum() == pytest.approx(1.0, abs=1e-6)

    # Метрики в v4_gm.json соответствуют строгому nested LOAO, а миелиновый v4.json не содержит gm_only
    v4_gm_meta = json.loads((RESOURCES / "section" / "v4_gm.json").read_text(encoding="utf-8"))
    gm_val = v4_gm_meta["gm_only"]["validation"]
    assert gm_val["protocol"] == "nested_loao"
    assert gm_val["loao"]["within_1"] >= 0.60
    assert gm_val["loao"]["ci90_coverage"] >= 0.90
    assert gm_val["loao"]["thoracic_within_1"] >= 0.38
    assert section_v4.OUT.is_file() and section_v4.OUT_GM.is_file()
    v4_main = json.loads((RESOURCES / "section" / "v4.json").read_text(encoding="utf-8"))
    assert "gm_only" not in v4_main


def test_pipeline_neun_attaches_gm_only_v4_and_feeds_sequence(tmp_path):
    img, truth = synthetic.section("L5_M", "neun", seed=17, um_per_px=4.0)
    img_path = tmp_path / "l5_neun.png"
    io.imwrite(img_path, img)
    pts_path = tmp_path / "points.json"
    pts_path.write_text(
        json.dumps({"points": [{"x": float(q["x"]), "y": float(q["y"]), "sure": True} for q in truth["neurons"]]}),
        encoding="utf-8",
    )
    out_dir = tmp_path / "run"
    out_dir.mkdir()
    cfg = {
        "id": "NeuN L5",
        "map_version": 2,
        "image": str(img_path),
        "stain": "neun",
        "um_per_px": 4.0,
        "points": str(pts_path),
        "quarter_turns": 0,
        "level": {"fraction_log_sd": 0.6, "min_mass": 0.5, "measure": "iou_stretch", "validation": ""},
        "candidates": 3,
        "min_agreement": 0.7,
        "position": None,
        "notes": [],
        "name_atlas": True,
    }
    res_bundle = pipeline_neun.run(cfg, out_dir)
    res = res_bundle["result"]
    research = res["level"].get("research")
    assert isinstance(research, dict)
    assert research["version"] == 4
    assert research["mode"] == "gm_only"
    assert research["segment"] in CAT
    assert len(research["interval"]) == 2
    assert sum(research["profile"].values()) == pytest.approx(1.0, abs=1e-4)

    # HTML-отчёт NeuN включает блок дополнительной оценки v4 (по серому веществу)
    html = (out_dir / "report.html").read_text(encoding="utf-8")
    assert "Дополнительная оценка (по серому веществу)" in html and "Интервал 90 %" in html

    # Единый декодер серии подхватывает v4-профиль NeuN (from_v4=True)
    obs = sequence.extract_observation(res, current_um_per_px=4.0, stain="neun")
    assert obs is not None
    assert obs.from_v4 is True
    assert obs.gray_mm2 is not None and obs.gray_mm2 > 0
    assert obs.white_mm2 is None

    # 1) Для котёнка взрослая модель v4_gm не прикрепляется
    kit_dir = tmp_path / "run_kit"
    kit_dir.mkdir()
    res_kit = pipeline_neun.run({**cfg, "specimen": {"species": "кошка", "age_group": "young", "age_days": 21}}, kit_dir)["result"]
    assert "research" not in res_kit["level"]

    # 2) Для точного повтора 0.0.4 (research_version=None) v4_gm не прикрепляется
    rep_dir = tmp_path / "run_rep"
    rep_dir.mkdir()
    res_rep = pipeline_neun.run({**cfg, "research_version": None}, rep_dir)["result"]
    assert "research" not in res_rep["level"]

    # 3) При отказе основной оценки (min_mass=0.999) v4_gm прикрепляется И в result.json, И в report.html
    ref_dir = tmp_path / "run_ref"
    ref_dir.mkdir()
    res_ref = pipeline_neun.run({**cfg, "level": {**cfg["level"], "min_mass": 0.999}}, ref_dir)["result"]
    assert res_ref["level"]["refused"] is True
    assert res_ref["level"]["research"]["version"] == 4
    assert res_ref["level"]["research"]["mode"] == "gm_only"
    ref_html = (ref_dir / "report.html").read_text(encoding="utf-8")
    assert "Дополнительная оценка (по серому веществу)" in ref_html and "Интервал 90 %" in ref_html


def test_outline_drawn_kitten_cap_and_augmentations_syntax():
    path = Path(__file__).resolve().parents[2] / "spinalatlas" / "build" / "outline_drawn.py"
    src = path.read_text(encoding="utf-8")
    ast.parse(src)
    assert "0.82" in src
    assert "low_contrast" in src
    assert "tear" in src
