"""Контуры на трудных снимках. Помехи нарисованы, ответ известен; настоящие кадры в открытые тесты не входят."""
import cv2
import numpy as np
import pytest
from shapely.geometry import shape

from spinalatlas.core import io, outline, pipeline, segment, synthetic
from spinalatlas.core.paths import init_workspace, use_workspace

NEW = {"fraction_log_sd": 0.6, "min_mass": 0.5, "measure": "iou_stretch"}


def mask(poly, like, k):
    m = np.zeros(like.shape, np.uint8)
    cv2.fillPoly(m, [np.round(np.array(shape(poly).exterior.coords) * k).astype(np.int32)], 1)
    return m


def dice(a, b):
    return 2 * (a & b).sum() / (a.sum() + b.sum())


@pytest.mark.parametrize("trouble", [*synthetic.TROUBLES, "all"])
def test_troubles_do_not_spoil_the_contour(trouble):
    img, truth = synthetic.section("L5_M", "myelin", 4)
    img, names = synthetic.spoil(img, truth, 11, synthetic.TROUBLES if trouble == "all" else (trouble,))
    s = segment.myelin(img)
    assert names and dice(s["gm"], mask(truth["gray_matter"], s["gm"], s["scale"])) > 0.9
    assert dice(s["cord"], mask(truth["cord"], s["cord"], s["scale"])) > 0.94
    assert np.hypot(*(np.array(s["canal"]) / s["scale"] - truth["canal_px"])) < 0.05 * img.shape[1]


def test_clean_section_keeps_the_old_contour():
    """Там, где прежний способ справляется, ответ не меняется ни на пиксель: иначе старые расчёты перестанут повторяться."""
    img = synthetic.section("L4_M", "myelin", 3)[0]
    s = segment.myelin(img)
    f = s["scale"]
    was = segment._simple(cv2.resize(img, None, fx=f, fy=f, interpolation=cv2.INTER_AREA))
    assert (s["gm"] == was["gm"]).all() and (s["cord"] == was["cord"]).all() and s["canal"] == was["canal"] and s["doubts"] == []


def test_scrap_is_refused_and_not_mapped(tmp_path):
    """Раньше клочок у края среза давал уверенный ответ T12. Теперь это отказ с объяснением."""
    img = np.full((900, 1100, 3), 245, np.uint8)
    cv2.ellipse(img, (550, 450), (420, 330), 0, 0, 360, (70, 80, 90), -1)
    cv2.circle(img, (560, 470), 22, (240, 240, 240), -1)
    with pytest.raises(segment.NotFound, match="обведите серое вещество|Канал можно указать|не найдено"):
        with use_workspace(init_workspace(tmp_path)):
            io.imwrite("images/a.png", img)
            pipeline.run_config({"id": "s", "image": "images/a.png", "stain": "myelin", "um_per_px": None, "level": NEW, "candidates": 2, "min_agreement": 0.7}, tmp_path / "out")


def test_odd_shape_is_not_named(tmp_path):
    """Круг вместо бабочки: остаются контур и объяснение отказа, без карты и сегмента."""
    img = np.full((900, 1100, 3), 245, np.uint8)
    cv2.ellipse(img, (550, 450), (420, 330), 0, 0, 360, (70, 80, 90), -1)
    cv2.ellipse(img, (430, 420), (210, 120), 35, 0, 360, (170, 185, 195), -1)
    cv2.circle(img, (430, 425), 12, (246, 247, 248), -1)
    s = segment.myelin(img)
    assert s["doubts"][0] == segment.NOT_BUTTERFLY
    with use_workspace(init_workspace(tmp_path)):
        io.imwrite("images/a.png", img)
        r = pipeline.run_config({"id": "s", "image": "images/a.png", "stain": "myelin", "um_per_px": None, "level": NEW, "candidates": 2, "min_agreement": 0.7}, tmp_path / "out")
    assert r["result"]["level"]["refused"] and segment.NOT_BUTTERFLY in r["result"]["doubts"] and "отказ" in r["text"]
    assert not r["result"]["candidates"] and not (tmp_path / "out/labels.tif").exists()
    assert segment.NOT_BUTTERFLY in (tmp_path / "out/report.html").read_text(encoding="utf-8")


def test_axis_of_a_tilted_section():
    img, truth = synthetic.section("L4_M", "myelin", 3)
    gm = mask(truth["gray_matter"], img[..., 0], 1)
    h, w = gm.shape
    turned = cv2.warpAffine(gm, cv2.getRotationMatrix2D(tuple(truth["canal_px"]), 7, 1), (w, h))
    a = outline.Axis(turned)
    assert abs(a.tilt + 7) <= 1 and a.same > 0.97
    x, y = a.m @ [*truth["canal_px"], 1]
    assert abs(x - a.at[0]) < 0.01 * w
