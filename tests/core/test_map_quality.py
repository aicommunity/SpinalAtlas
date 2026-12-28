"""Контроль совмещения без переноса чужой метки в результат."""
import json

import numpy as np
import pytest
from shapely.geometry import Polygon, box

from spinalatlas.core import map_quality, pipeline, pipeline_neun, regions
from spinalatlas.server import sources
from spinalatlas.tasks.builtin import MyelinParams, NeuronParams


def test_conflicting_segment_requires_an_explicit_choice():
    estimate = {"best_segment": "L4"}
    notes = []
    assert pipeline.position_issue({}, estimate, "L3_M", notes) == {"code": "position_mismatch", "segment": "L4", "position": "L3_M"}
    assert pipeline.position_issue({}, estimate, "L4_R", notes) is None
    assert pipeline.position_issue({"map_version": None}, estimate, "L3_M", notes) is None
    assert not notes
    assert pipeline.position_issue({"position": "L3_M"}, estimate, "L3_M", notes) is None
    assert "L4" in notes[0] and "L3_M" in notes[0]
    assert estimate == {"best_segment": "L4"}
    saved = {"level": {"best_segment": "L4", "refused": False}, "candidates": {"L3_M": 0.6, "L4_R": 0.4}}
    assert map_quality.selection_reason(saved)
    assert not map_quality.selection_reason(dict(saved, position="L3_M"))
    assert map_quality.selection_reason(dict(saved, position="L3_M", measurement_position="L4_R"))
    assert map_quality.selection_reason(dict(saved, position="L4_R"))


@pytest.mark.parametrize("params", [MyelinParams(image="im"), NeuronParams(image="im", points="p.json")])
def test_map_version_is_frozen_but_not_in_the_form(params):
    assert params.model_dump()["map_version"] == 1
    assert "map_version" not in type(params).model_json_schema()["properties"]


def test_bad_candidate_is_not_dropped_or_repaired_before_the_vote():
    valid = dict(name="II", side="left", polygon=box(0, 0, 5, 5))
    invalid = dict(valid, polygon=Polygon([(1, 0), (0, 0), (2, 1), (0, 3)]))
    assert not invalid["polygon"].is_valid
    maps = {"L3_R": [valid], "L3_C": [invalid]}
    assert map_quality.invalid_region(maps) == {"position": "L3_C", "side": "left", "structure": "II"}
    assert not invalid["polygon"].is_valid
    assert map_quality.invalid_region({"L3_R": [valid]}) is None
    assert map_quality.invalid_region({"L3_R": []})["position"] == "L3_R"


def test_hole_and_uncovered_pixels_are_not_votes():
    region = box(0, 0, 12, 12).difference(box(3, 3, 9, 9))
    maps = {"A": [{"polygon": region, "name": "VII"}]}
    for main in [None, "A"]:
        _, labels, votes = pipeline.consensus(maps, {"A": 1.0}, (16, 16), 1.0, main)
        assert labels[6, 6] == labels[14, 14] == -1
        assert votes[6, 6] == votes[14, 14] == 0
        assert labels[2, 2] == 0 and votes[2, 2] == 1
    _, old, _ = pipeline.consensus(maps, {"A": 1.0}, (16, 16), 1.0, preserve_holes=False)
    assert old[6, 6] == 0


def test_atom_on_internal_border_is_unassigned_even_if_an_alternative_agrees():
    gray = box(0, 0, 4, 2)
    maps = {"A": [{"name": "I", "polygon": box(0, 0, 2, 2)}, {"name": "II", "polygon": box(2, 0, 4, 2)}],
            "B": [{"name": "I", "polygon": gray}]}
    rows = [{"side": "left", "area_px": ""}]
    res = pipeline_neun.measure_profiles(rows, np.array([[2.0, 1.0]]), gray, maps, {"A": .8, "B": .2}, "A", {"min_agreement": .7})
    assert rows[0]["region"] == regions.UNNAMED and rows[0]["sure"] == 0 and rows[0]["alternative"] == "I"
    assert res["assigned"] == 0 and res["unassigned"] == 1 and res["sure_share"] is None


def test_saved_overlay_is_checked_after_verifying_its_hash(tmp_path):
    overlay = sources.Sources(tmp_path)
    valid = [[0, 0], [1, 0], [1, 1]]
    crossed = [[0, 0], [2, 1], [1, 1], [2, 0]]
    keep = {"rings": [valid], "name": "II", "side": "right"}
    drop = {"rings": [crossed], "name": "II", "side": "left"}
    pool = {"rings": [valid], "wide": [crossed], "muscle": "test", "side": "left"}
    raw = {"levels": {"L4_C": {"projected": {"regions": [keep, drop], "pools": [pool]}}}}
    key = sources.digest(raw)
    path = overlay.root / "overlays" / f"{key}.json"
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps(raw), encoding="utf-8")
    shown = overlay.saved(key)
    assert shown == sources.checked_overlay(raw)
    assert len(shown["warnings"]) == 2 and "L4_C" in shown["warnings"][0]
    assert shown["levels"]["L4_C"]["projected"] == {"regions": [keep]}
    assert json.loads(path.read_bytes()) == raw
    path.write_text(json.dumps(shown), encoding="utf-8")
    assert overlay.saved(key) is None
