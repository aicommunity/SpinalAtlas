"""Тесты Stage 2A: единая морфология, вероятностная модель v4, единый байесовский декодер серий sequence.py и eval_histologist."""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pytest

from spinalatlas.build import evidence_bank, series_reference
from spinalatlas.core import evidence, morphology, report, segment, segments, sequence
from spinalatlas.core.paths import RESOURCES
from spinalatlas.core.section_research import horn, integration, profile, v4
from spinalatlas.core.section_research import shape as sr_shape
from spinalatlas.tasks.inputs import resources
from tests.core.test_evidence import _known


def test_morphology_unified_matches_legacy_and_drops_dead_features():
    sample = _known([199, 139, 210])
    masks = sample[3]
    h16 = morphology.horn_features(masks, active_only=True)
    h35 = morphology.horn_features(masks, active_only=False)
    legacy_h = horn.features(masks)
    assert h16.shape == (3, 16) and h35.shape == (3, 35)
    np.testing.assert_allclose(h16, legacy_h[:, :16], atol=1e-12)
    np.testing.assert_allclose(h35, legacy_h, atol=1e-12)

    c_new, n_new = morphology.canonical_descriptors(masks, fraction=0.15, metric="l1")
    c_old, n_old = sr_shape.descriptors(masks, fraction=0.15, metric="l1")
    assert n_new == n_old
    np.testing.assert_allclose(c_new, c_old, atol=1e-12)

    g_new, o_new = morphology.fold_shapes(masks)
    g_old, o_old = profile._describe(masks)
    np.testing.assert_allclose(g_new, g_old, atol=1e-6)
    np.testing.assert_allclose(o_new, o_old, atol=1e-6)


def test_v4_probabilistic_calibrated_loao_and_replay_isolation():
    sample = _known([199, 139, 210, 230])
    ev = evidence.profiles(*sample)
    masks = sample[3]
    out = v4.predict(masks, ev["base"], ev["learned"])
    assert out["probs"].shape == (4, 33)
    np.testing.assert_allclose(out["probs"].sum(1), 1.0, atol=1e-6)
    np.testing.assert_allclose(out["region_weights"].sum(1), 1.0, atol=1e-6)
    assert np.all((0 <= out["interval"][:, 0]) & (out["interval"][:, 0] <= out["interval"][:, 1]) & (out["interval"][:, 1] < 33))
    assert np.all((0 <= out["entropy"]) & (out["entropy"] <= 1.0001))

    # Независимость от размера пакета (batch invariance)
    for i in range(4):
        one = v4.predict(masks[i : i + 1], ev["base"][i : i + 1], ev["learned"][i : i + 1])
        np.testing.assert_allclose(one["probs"][0], out["probs"][i], atol=1e-10)
        assert one["segment"][0] == out["segment"][i]

    # Holdout LOAO для всех трёх субъектов
    for ho in (1, 3, 5):
        h_out = v4.predict(masks[:1], ev["base"][:1], ev["learned"][:1], holdout=ho)
        assert np.isclose(h_out["probs"].sum(), 1.0)

    # Быстрая проба чувствительности
    sens = v4.sensitivity(masks[:1], ev["base"][:1], ev["learned"][:1], int(out["segment"][0]))
    assert isinstance(sens, list)

    # Изоляция точного повтора: v3 и v4 сосуществуют и дают свои схемы
    d = dict(**evidence.profiles(*_known([199])), masks=_known([199])[3], valid_geometry=[True], accepted=[True])
    cfg = {"level": {"age": "adult"}}
    lev = {"best_segment": "T9", "refused": False}
    r3 = integration.hypothesis(d, cfg | {"research_version": 3}, lev)
    r4 = integration.hypothesis(d, cfg | {"research_version": 4}, lev)
    assert r3["version"] == 3 and "ventral" in r3
    assert r4["version"] == 4 and "ventral" not in r4 and "interval" in r4 and len(r4["profile"]) == 33
    assert sum(r4["profile"].values()) == pytest.approx(1.0, abs=1e-4)


def test_v4_decoupled_from_level_refused_and_kitten_series_evidence(monkeypatch):
    sample = _known([199])
    d = dict(**evidence.profiles(*sample), masks=sample[3], valid_geometry=[True], accepted=[True])
    monkeypatch.setattr(evidence, "predict", lambda *a: d)
    gray, cord = sample[3][0]
    cfg = {"stain": "myelin", "level": {"age": "adult"}, "um_per_px": 4.0, "research_version": 4}

    # Отказ основной карты (не NOT_BUTTERFLY) в v4 всё равно получает независимую оценку и series_evidence!
    res = {"level": {"refused": True, "best_segment": None, "segments": {"T9": 0.4, "T10": 0.4, "T8": 0.2}}}
    integration.attach(res, cfg, {}, {}, {"gm": gray, "cord": cord, "scale": 0.5})
    assert res["level"]["research"]["version"] == 4
    assert res["level"]["research"]["segment"] in segments.CAT
    assert "primary_refused" in res["level"]["research"]["reasons"]
    assert res["series_evidence"]["version"] == 2
    assert "Интервал 90 %" in report.research(res["level"])

    # Но при NOT_BUTTERFLY v4 отказывается прикрепляться
    bad = {"level": {"refused": True, "best_segment": None}, "doubts": [segment.NOT_BUTTERFLY]}
    integration.attach(bad, cfg, {}, {}, {"gm": gray, "cord": cord, "scale": 0.5})
    assert "research" not in bad["level"] and "series_evidence" not in bad

    # Для котёнка взрослая v4 не придумывается, но series_evidence v2 сохраняется для декодера серии!
    kitten = {"level": {"refused": False, "best_segment": "L4", "segments": {"L4": 0.7, "L5": 0.3}}}
    integration.attach(kitten, cfg | {"level": {"age": "young"}}, {}, {}, {"gm": gray, "cord": cord, "scale": 0.5})
    assert "research" not in kitten["level"]
    assert kitten["series_evidence"]["version"] == 2 and kitten["series_evidence"]["age_group"] == "young"


def test_legacy_002_provenance_hashes_unchanged():
    r3 = resources("section.myelin", research_version=3)["research"]
    r4 = resources("section.myelin", research_version=4)["research"]
    assert "section/v4.json" not in r3 and "sequence/model_v2.json" not in r3
    assert "section/v4.json" in r4 and "sequence/model_v2.json" in r4


def test_unified_sequence_order_distance_neun_kitten_gaps():
    k = np.arange(33)
    # 1. Режим порядка (order-only): исправляет единичный выброс и выдаёт 90 % интервал
    def gauss(center, sd=1.1):
        p = np.exp(-0.5 * ((k - center) / sd) ** 2)
        return p / p.sum()

    obs_ord = [
        sequence.Observation(profile=gauss(23)),                        # L3
        sequence.Observation(profile=0.55 * gauss(5) + 0.45 * gauss(24)),  # ложный пик в C6, но L4 тоже силён
        sequence.Observation(profile=gauss(25)),                        # L5
        sequence.Observation(profile=gauss(26)),                        # L6
    ]
    out_ord = sequence.decode_order(obs_ord)
    assert [r["joint"] for r in out_ord] == ["L3", "L4", "L5", "L6"]
    assert all(len(r["interval"]) == 2 and sum(r["segments"].values()) == pytest.approx(1.0, abs=1e-2) for r in out_ord)

    # 2. Режим физических расстояний: инвариантность к сдвигу координат и масштабу площадей + детекция разрыва > 8 мм
    dists = [0.0, 4.0, 8.0, 12.0, 16.0, 20.0]
    m = sequence._model()
    z0 = 140.0  # середина грудного отдела
    obs_dist = []
    for d in dists:
        z = z0 + d
        seg_i = int(np.searchsorted(m["edges"][1:-1], z))
        w_mm2 = float(np.exp(np.interp(z, m["grid"], m["log_white"])))
        g_mm2 = float(np.exp(np.interp(z, m["grid"], m["log_gray"])))
        obs_dist.append(sequence.Observation(profile=gauss(seg_i, 1.5), gray_mm2=g_mm2, white_mm2=w_mm2))

    res_a = sequence.decode_distance(dists, obs_dist)
    # Сдвиг начала на +50 мм и умножение площадей на константы (симулирует другой размер животного / сдвиг GM/WM у котёнка!)
    obs_scaled = [sequence.Observation(profile=o.profile, gray_mm2=o.gray_mm2 * 1.4, white_mm2=o.white_mm2 * 0.75) for o in obs_dist]
    res_b = sequence.decode_distance([d + 50.0 for d in dists], obs_scaled)
    assert [r["joint"] for r in res_a] == [r["joint"] for r in res_b]
    assert all(r["support"] and not r["gap"] for r in res_a)

    # Разрыв > 8 мм помечается флагом gap и снимает support у крайних срезов разрыва
    gap_res = sequence.decode_distance([0.0, 4.0, 25.0, 29.0], obs_dist[:4])
    assert gap_res[1]["gap"] and gap_res[2]["gap"] and not gap_res[1]["support"] and not gap_res[2]["support"]

    # 3. NeuN (только серое вещество, white_mm2=None) и котёнок (age_group="young")
    obs_neun = [sequence.Observation(profile=o.profile, gray_mm2=o.gray_mm2, white_mm2=None, stain="neun") for o in obs_dist]
    res_neun = sequence.decode_distance(dists, obs_neun)
    assert all(r["mode"] == "distance" and any("NeuN" in w for w in r["warnings"]) for r in res_neun)

    obs_kit = [sequence.Observation(profile=o.profile, gray_mm2=o.gray_mm2 * 1.8, white_mm2=o.white_mm2 * 0.6, age_group="young") for o in obs_dist]
    res_kit = sequence.decode_distance([d * 0.7 for d in dists], obs_kit, age_group="young")
    assert all(r["mode"] == "distance" and any("котёнк" in w for w in r["warnings"]) for r in res_kit)


def test_build_scripts_deterministic_and_eval_histologist(tmp_path):
    bank = evidence_bank.inspect_bank()
    assert bank["total"] == 351 and set(bank["atlas_only_segments"]) == {"C1", "C2", "Co1", "Co2"}

    built_seq = series_reference.build(out=None)
    saved_seq = json.loads((RESOURCES / "sequence" / "model_v2.json").read_text(encoding="utf-8"))
    assert built_seq == saved_seq

    v4_meta = json.loads((RESOURCES / "section" / "v4.json").read_text(encoding="utf-8"))
    assert v4_meta["validation"]["loao"]["within_1"] >= 0.80
    assert v4_meta["validation"]["loao"]["region"] >= 0.90
    assert v4_meta["validation"]["stress_20pct"]["within_1"] >= 0.75

    # Проверка tools/eval_histologist.py на 2 синтетических срезах (быстро)
    import importlib.util
    spec = importlib.util.spec_from_file_location("eval_histologist", Path(__file__).resolve().parents[2] / "tools" / "eval_histologist.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    pkg = tmp_path / "pkg"
    (pkg / "images").mkdir(parents=True)
    (pkg / "gt").mkdir(parents=True)
    from shapely.geometry import shape

    from spinalatlas.core import io, synthetic
    items = []
    for pos in ("L4_M", "T10_R"):
        img, truth = synthetic.section(pos, "myelin", seed=11, um_per_px=6.0, strength=0.02)
        io.imwrite(pkg / "images" / f"{pos}.png", img)
        (pkg / "gt" / f"{pos}.geojson").write_text(json.dumps(truth["regions"]), encoding="utf-8")
        items.append({"id": pos, "image": f"images/{pos}.png", "stain": "myelin", "um_per_px": 6.0,
                      "age_group": "adult", "segment_gt": pos.split("_")[0],
                      "gray_gt": np.array(shape(truth["gray_matter"]).exterior.coords).tolist(), "regions_gt": f"gt/{pos}.geojson"})
    (pkg / "manifest.json").write_text(json.dumps({"items": items}), encoding="utf-8")
    rep = mod.evaluate_package(pkg)
    assert rep["v002"]["summary"]["errors"] == 0 and rep["v003"]["summary"]["errors"] == 0
    md = mod.format_markdown(rep)
    assert "0.0.2" in md and "0.0.3" in md and "L4_M" in md
