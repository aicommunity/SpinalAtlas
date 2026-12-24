import numpy as np
import pytest
from shapely.geometry import Polygon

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


def test_vote_and_nested_region():
    v = pn.vote([["VII", "", "IX"], ["VII", "VIII", "VIII"], ["VI", "", "VIII"]], [0.5, 0.3, 0.2])
    assert v[0][:3] == ("VII", pytest.approx(0.8), "VI")
    assert v[1][0] == pn.OUT and v[2][0] == "IX"
    big, small = Polygon([(0, 0), (4, 0), (4, 4), (0, 4)]), Polygon([(1, 1), (2, 1), (2, 2), (1, 2)])
    assert assign.label_points([{"name": "IX", "polygon": small}, {"name": "VIII", "polygon": big}], np.array([(1.5, 1.5), (3, 3), (9, 9)])) == ["IX", "VIII", ""]
