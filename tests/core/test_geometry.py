import numpy as np
import pytest
from shapely.geometry import Polygon

from spinalatlas.core import atlas, io, level, segment


def test_cyrillic_path_roundtrip(tmp_path):
    img = np.random.default_rng(0).integers(0, 255, (20, 30, 3), np.uint8)
    io.imwrite(tmp_path / "весь срез.png", img)
    assert (io.imread(tmp_path / "весь срез.png") == img).all()


def test_polygon_is_in_mm_with_origin_at_canal():
    m = np.zeros((200, 200), np.uint8)
    m[60:140, 100:181] = 1  # 80 строк; срединная линия проходит через центр столбца 180, канал — строки 100
    (p,) = atlas.to_polygons(m, mid=180, zero=100, k=0.01)
    assert p.bounds == pytest.approx((0, -0.395, 0.805, 0.405))
    assert p.area == pytest.approx(0.805 * 0.80)


def half_shape(scale=1.0):
    return Polygon(np.array([(0, 0.2), (0.6, 0.5), (1.0, 1.5), (1.6, 1.3), (1.2, 0.2), (1.3, -1.0), (0.7, -1.2), (0.4, -0.3), (0, -0.2)]) * scale)


def position(scale=1.0):
    return {"gray_matter": half_shape(scale), "cord": Polygon(np.array([(0, 2.5), (2, 2), (3, 0), (2, -2), (0, -2.4)]) * scale)}


@pytest.mark.parametrize("metric", ["iou_cord", "iou_shape", "hu"])
def test_distance_ignores_size(metric):
    a, b = level.from_atlas(position()), level.from_atlas(position(1.7))
    assert level.distance([a], [b], metric)[0, 0] < 0.03


def test_left_and_right_sides_of_symmetric_section_agree():
    import cv2
    k, cx, cy = 60, 250, 200
    gm, cord = np.zeros((401, 501), np.uint8), np.zeros((401, 501), np.uint8)
    pos = position()
    for name, mask in (("gray_matter", gm), ("cord", cord)):
        xy = np.array(pos[name].exterior.coords)
        for sign in (-1, 1):
            cv2.fillPoly(mask, [np.round(np.c_[cx + sign * k * xy[:, 0], cy - k * xy[:, 1]]).astype(np.int32)], 1)
    left, right = (level.from_masks(gm, cord, (cx, cy), s) for s in ("left", "right"))
    assert level.distance([left], [right], "iou_cord")[0, 0] < 0.03
    assert level.distance([left], [level.from_atlas(pos)], "iou_cord")[0, 0] < 0.05


def test_myelin_finds_butterfly_and_canal():
    import cv2
    img = np.full((800, 1047, 3), 245, np.uint8)
    cv2.ellipse(img, (520, 400), (450, 340), 0, 0, 360, (50, 50, 50), -1)
    truth = np.zeros((800, 1047), np.uint8)
    for sign in (-1, 1):
        xy = np.array(half_shape().exterior.coords)
        cv2.fillPoly(truth, [np.round(np.c_[520 + sign * 130 * xy[:, 0], 400 - 130 * xy[:, 1]]).astype(np.int32)], 1)
    img[truth > 0] = (170, 190, 205)
    cv2.circle(img, (520, 402), 9, (250, 250, 250), -1)
    s = segment.myelin(img)
    dice = 2 * (s["gm"] & truth).sum() / (s["gm"].sum() + truth.sum())
    assert dice > 0.95
    assert np.hypot(s["canal"][0] - 520, s["canal"][1] - 402) < 3
