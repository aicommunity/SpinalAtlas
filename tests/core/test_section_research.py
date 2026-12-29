"""Regression cases for advisory section estimates and primary map isolation."""

import json
from zipfile import BadZipFile

import numpy as np
import pytest

from spinalatlas.core import evidence, report, segments
from spinalatlas.core.section_research import horn, integration, orientation, stability
from spinalatlas.tasks.builtin import MyelinParams
from spinalatlas.tasks.inputs import provenance
from tests.core.test_evidence import _known


def test_thoracic_gates_and_non_thoracic_invariance():
    # Dimensionless illustrative measurements, without case identifiers.
    shape = np.zeros((5, len(horn.NAMES)))
    for column, value in {
        "height": 0.41,
        "width": 0.50,
        "location": -0.07,
        "bridge_y": -0.18,
        "outer_kurt": 2.05,
        "h_d": 0.97,
        "hull_m": 0.995,
        "hull_v1": 0.96,
        "hull_v0": 0.72,
        "aspect": 1.30,
        "skew": -0.07,
    }.items():
        shape[:, horn.NAMES.index(column)] = value
    shape[1, horn.NAMES.index("hull_v0")] = 0.747
    shape[2, horn.NAMES.index("aspect")] = 1.55
    shape[2, horn.NAMES.index("skew")] = 0.05
    shape[3:, horn.NAMES.index("h_d")] = 0.85
    shape[3, horn.NAMES.index("bridge_y")] = -0.28
    shape[4, horn.NAMES.index("v0")] = 0.68
    stable = np.array([13, 13, 10, 14, 14])
    p = np.eye(33)[stable]
    out = stability.decide(p, stable, shape)
    np.testing.assert_array_equal(out["safe"], stable)
    assert [segments.CAT[i] for i in out["segment"]] == ["T10", "T10", "T12", "T7", "T7"]
    assert out["thoracic"].tolist() == ["caudal", "deep", "tail", "", ""]
    assert out["thoracic_veto"].tolist() == [False, False, False, True, True]
    for features in shape:
        o = stability.decide(np.eye(33), np.arange(33), np.tile(features, (33, 1)))
        np.testing.assert_array_equal(horn.DEPT[o["safe"]], horn.DEPT[o["segment"]])
        changed = o["safe"] != o["segment"]
        assert np.all(horn.DEPT[o["safe"][changed]] == 1)
        assert np.all(o["thoracic"][changed] != "")


def test_same_result_alone_and_in_batch():
    sample = _known([199, 139, 210, 230])
    p = evidence.profiles(*sample)["base"]
    masks = sample[3]
    o = stability.predict(masks, p)
    assert [segments.CAT[i] for i in o["segment"]] == ["T9", "L4", "T8", "T3"]
    for i in (0, 1, 2, 3):
        one = stability.predict(masks[i : i + 1], p[i : i + 1])
        for k in ("segment", "safe", "stable", "alternative", "thoracic", "horn"):
            assert one[k][0] == o[k][i]


def _data():
    sample = _known([199])
    return dict(**evidence.profiles(*sample), masks=sample[3], valid_geometry=[True], accepted=[True])


def test_hypothesis_preserves_limits_scale_and_orientation(monkeypatch):
    cfg = {"stain": "myelin", "level": {"limit": ["L1", "L3"]}, "position": "L1_R", "um_per_px": 4}
    d = _data()
    level = {"best_segment": "L1", "refused": False}
    assert orientation.alert(d["masks"][:, :, ::-1, ::-1]).tolist() == [True]
    for patch, code in [
        ({"masks": d["masks"][:, :, ::-1, ::-1]}, "orientation"),
        ({"accepted": [False]}, "low_mass"),
        ({"valid_geometry": [False]}, "geometry"),
    ]:
        result = integration.hypothesis({**d, **patch}, cfg, level)
        assert result["status"] == "refused" and result["reasons"] == [code] and "segment" not in result
    monkeypatch.setattr(evidence, "predict", lambda *args: d)
    res = {"level": dict(level), "candidates": {"L1_R": 1}}
    gray, cord = d["masks"][0]
    integration.attach(res, cfg, {}, {}, {"gm": gray, "cord": cord, "scale": 0.5})
    note = res["level"].pop("research")
    assert note["segment"] == "T9" and note["status"] == "review"
    assert set(note["reasons"]) >= {"differs", "large_disagreement", "manual_position", "outside_limit", "age_unknown"}
    assert sum(note["region_weights"].values()) == pytest.approx(1.0)
    assert json.dumps(note, allow_nan=False)
    series = res.pop("series_evidence")
    assert series["gray_mm2"] == pytest.approx(gray.sum() * 0.008**2)
    assert series["white_mm2"] == pytest.approx((cord.sum() - gray.sum()) * 0.008**2)
    assert res == {"level": level, "candidates": {"L1_R": 1}}


@pytest.mark.parametrize("error", [OSError, BadZipFile, KeyError])
def test_legacy_and_invalid_inputs(monkeypatch, error):
    def missing(*args):
        raise error("invalid resource")

    monkeypatch.setattr(evidence, "predict", missing)
    cfg = {"stain": "myelin", "level": {"age": "adult"}}
    for options in ({"research_version": None}, {"map_version": None}, {"atlas_dir": "external"}, {"level": {"age": "young"}}, {"stain": "neurons"}):
        res = {"level": {"refused": False}}
        integration.attach(res, cfg | options, {}, {}, {})
        assert res == {"level": {"refused": False}}
    res = {"level": {"refused": True}}
    integration.attach(res, cfg, {}, {}, {})
    assert res == {"level": {"refused": True}}
    res["level"]["refused"] = False
    integration.attach(res, cfg, {}, {}, {})
    assert res["level"]["research"]["status"] == "unavailable"
    assert "series_evidence" not in res and "segment" not in res["level"]["research"]


def test_report_and_frozen_resources():
    param = MyelinParams(image="file.png")
    assert param.research_version == 1
    assert "research_version" not in param.model_json_schema()["properties"]
    old = provenance("section.myelin", {"map_version": 1})["resources"]
    new = provenance("section.myelin", param.model_dump())["resources"]
    assert "research" not in old
    assert {k.split("/")[0] for k in new["research"]} == {"evidence", "section", "sequence"}
    assert all(len(digest) == 64 for digest in new["research"].values())
    assert report.research({}) == ""
    lev = {"best_segment": "T7", "research": {"segment": "T9", "alternative": "T10", "message": "<test>"}}
    page = report.research(lev)
    assert "&lt;test&gt;" in page and "Расходится" in page and "T10" in page
    assert report.research(dict(**lev, refused=True)) == ""
