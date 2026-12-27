import numpy as np
import pytest
from shapely.geometry import Polygon, box

from spinalatlas.core import assign
from spinalatlas.core import pipeline_neun as pn


def test_axis_frame_roundtrip_and_sides():
    h = np.array([(0, 20), (60, 50), (100, 150), (160, 130), (120, 20), (130, -100), (70, -120), (40, -30), (0, -20)], float)
    ring = np.vstack([h, (h * [-1, 1])[::-1]])
    a = np.radians(8)
    px = ring @ np.array([[np.cos(a), -np.sin(a)], [np.sin(a), np.cos(a)]]) + [900, 700]
    ring = np.array(Polygon(px).buffer(0).segmentize(5).exterior.coords)
    for side in ("left", "right"):
        f = pn.AxisFrame(ring, side)
        assert f.to_image(f.to_half(px)) == pytest.approx(px)
        p = f.to_image([(0.8, 0)])[0]
        assert (p[0] < 900) == (side == "left")
        assert f.to_image([(0, 0.5)])[0][1] < f.to_image([(0, -0.5)])[0][1]


def test_turn_matches_pixels():
    img = np.zeros((30, 50, 3), np.uint8)
    img[7, 41] = 255
    r, p = pn.turn(img, np.array([(41.0, 7.0)]), 1)
    x, y = p[0].astype(int)
    assert r[y, x, 0] == 255


def test_unassigned_profiles_are_neither_outside_nor_confident():
    pts = np.array([(1, 1), (3, 1), (5, 1), (8, 1)])
    labels = pn.profile_labels([{"name": "VII", "polygon": box(0, 0, 2, 2)}, {"name": "?", "polygon": box(2, 0, 4, 2)}], pts, box(0, 0, 6, 2))
    assert labels == ["VII", "?", "?", pn.OUT]
    rows = [{"region": n, "side": "right", "sure": 1, "area_px": ""} for n in labels]
    result = pn.profile_totals(rows, {"VII": 4.0, "?": 4.0}, 12.0, None)
    assert (result["assigned"], result["unassigned"], result["outside"]) == (1, 2, 1)
    assert result["inside"] == 3 and result["sure_share"] == 1
    assert result["density_status"] == "no_scale" and "density_per_mm2" not in result["regions"][0]


def test_nested_geometry_uses_one_area_and_one_primary_assignment():
    gray = box(0, 0, 10, 10)
    maps = {"A": pn.partition([{"name": "VII", "polygon": box(-1, -1, 11, 11)}, {"name": "CN", "polygon": box(1, 1, 3, 3)}], gray),
            "B": [{"name": "VII", "polygon": gray}]}
    rows = [{"side": "left", "area_px": "30"}]
    r = pn.measure_profiles(rows, np.array([[2, 2]]), gray, maps, {"A": 0.1, "B": 0.9}, "A", {"um_per_px": 100.0, "min_agreement": 0.7})
    assert rows[0]["region"] == "CN" and rows[0]["sure"] == 0
    assert rows[0]["alternative"] == "VII" and rows[0]["assignment"] == "assigned"
    q = {t["region"]: t for t in r["regions"]}
    assert q["CN"]["density_per_mm2"] == pytest.approx(25.0)
    assert q["VII"]["area_share"] == 0.96 and q["VII"]["density_per_mm2"] == 0
    assert r["candidate_regions"]["B"][0]["density_per_mm2"] == pytest.approx(1.0)


def test_vote_and_nested_region():
    v = pn.vote([["VII", "", "IX"], ["VII", "VIII", "VIII"], ["VI", "", "VIII"]], [0.5, 0.3, 0.2])
    assert v[0][:3] == ("VII", pytest.approx(0.8), "VI")
    assert v[1][0] == pn.OUT and v[2][0] == "IX"
    big, small = Polygon([(0, 0), (4, 0), (4, 4), (0, 4)]), Polygon([(1, 1), (2, 1), (2, 2), (1, 2)])
    assert assign.label_points([{"name": "IX", "polygon": small}, {"name": "VIII", "polygon": big}], np.array([(1.5, 1.5), (3, 3), (9, 9)])) == ["IX", "VIII", ""]
