"""Контуры сетью. Помехи нарисованы, ответ известен."""
import cv2
import numpy as np
import pytest
from shapely.geometry import shape

from spinalatlas.core import outline_net, segment, synthetic
from spinalatlas.tasks.builtin import MyelinParams


def mask(poly, s):
    m = np.zeros(s["gm"].shape, np.uint8)
    return cv2.fillPoly(m, [np.round(np.array(shape(poly).exterior.coords) * s["scale"]).astype(np.int32)], 1)


def dice(a, b):
    return 2 * (a & b).sum() / (a.sum() + b.sum())


@pytest.mark.parametrize("trouble", [None, *synthetic.TROUBLES, "all"])
def test_troubles_do_not_spoil_the_contour(trouble):
    img, truth = synthetic.section("L5_M", "myelin", 4)
    if trouble:
        img = synthetic.spoil(img, truth, 11, synthetic.TROUBLES if trouble == "all" else (trouble,))[0]
    s = segment.myelin(img, how="net")
    assert dice(s["gm"], mask(truth["gray_matter"], s)) > 0.95 and dice(s["cord"], mask(truth["cord"], s)) > 0.97
    assert np.hypot(*(np.array(s["canal"]) / s["scale"] - truth["canal_px"])) < 0.01 * img.shape[1]


@pytest.mark.parametrize("position", ["C2_M", "C7_M", "T6_R", "S2_M"])
def test_small_and_shifted_section_is_seen(position):
    """Срез занимает малую часть снимка и сдвинут: сеть смотрит второй раз, поближе."""
    img, truth = synthetic.section(position, "myelin", 2, um_per_px=8)
    h, w = img.shape[:2]
    wide = np.full((2 * h, 2 * w, 3), img[2, 2], np.uint8)
    wide[h // 5:h // 5 + h, w // 2:w // 2 + w] = img
    s = segment.myelin(wide, how="net")
    m = np.zeros(wide.shape[:2], np.uint8)
    cv2.fillPoly(m, [np.round(np.array(shape(truth["gray_matter"]).exterior.coords) + [w // 2, h // 5]).astype(np.int32)], 1)
    m = cv2.resize(m, s["gm"].shape[::-1], interpolation=cv2.INTER_NEAREST)
    assert dice(s["gm"], m) > 0.93


def test_answer_is_the_same_every_time():
    img = synthetic.section("L4_M", "myelin", 3)[0]
    a, b = (segment.myelin(img, how="net") for _ in range(2))
    assert (a["gm"] == b["gm"]).all() and (a["cord"] == b["cord"]).all() and a["canal"] == b["canal"]


def test_disagreement_is_told(monkeypatch):
    img = synthetic.section("L4_M", "myelin", 3)[0]
    assert segment.TWO_WAYS not in segment.myelin(img, how="net")["doubts"]
    found = outline_net.find
    monkeypatch.setattr(outline_net, "find", lambda im: (lambda n: n | {"gm": cv2.erode(n["gm"], np.ones((25, 25), np.uint8))})(found(im)))
    assert segment.TWO_WAYS in segment.myelin(img, how="net")["doubts"]


def test_old_way_answers_when_the_network_sees_nothing(monkeypatch):
    img = synthetic.section("L4_M", "myelin", 3)[0]
    old = segment.myelin(img)
    monkeypatch.setattr(outline_net, "find", lambda im: None)
    new = segment.myelin(img, how="net")
    assert (old["gm"] == new["gm"]).all() and old["canal"] == new["canal"]


def test_blank_picture_is_refused():
    with pytest.raises(segment.NotFound):
        segment.myelin(np.full((800, 1000, 3), 240, np.uint8), how="net")


def test_edge_drawn_by_a_human_holds():
    img, truth = synthetic.section("L4_M", "myelin", 3)
    edge = np.array(shape(truth["cord"]).buffer(-12).exterior.coords)
    s = segment.myelin(img, edge=edge, how="net")
    assert dice(s["cord"], mask(truth["cord"], s)) < 1 and not (s["gm"] & (1 - s["cord"])).any()


def test_network_checks_the_old_way(monkeypatch):
    """checked: контур прежний, пока он похож на бабочку; о расхождении сказано; если прежний способ не справился, отвечает сеть."""
    img, truth = synthetic.section("L4_M", "myelin", 3)
    old, new = segment.myelin(img), segment.myelin(img, how="checked")
    assert (old["gm"] == new["gm"]).all() and old["canal"] == new["canal"] and new["doubts"] == old["doubts"]
    found = outline_net.find
    with monkeypatch.context() as m:
        m.setattr(outline_net, "find", lambda im: (lambda n: n | {"gm": cv2.erode(n["gm"], np.ones((25, 25), np.uint8))})(found(im)))
        s = segment.myelin(img, how="checked")
        assert segment.TWO_WAYS in s["doubts"] and (s["gm"] == old["gm"]).all()
    for fail in (lambda *a: (_ for _ in ()).throw(segment.NotFound("нет")), lambda *a: old | {"seen": True, "doubts": [segment.NOT_BUTTERFLY]}):
        monkeypatch.setattr(segment, "_automatic", fail)
        s = segment.myelin(img, how="checked")
        assert dice(s["gm"], mask(truth["gray_matter"], s)) > 0.95 and segment.NOT_BUTTERFLY not in s["doubts"]


def test_new_jobs_use_the_network_and_old_ones_do_not():
    assert MyelinParams(image="a.png").contour is None  # пусто — выбирает программа; чем считали на самом деле, пишется в результат
    assert (segment.myelin.__defaults__ or ())[-1] == "rules"
