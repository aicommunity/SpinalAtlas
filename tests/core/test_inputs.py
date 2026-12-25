"""Всё, что человек сообщил о срезе, доходит до результата: поворот, контур, канал, разметка нейронов, масштаб."""
import csv
import json

import cv2
import numpy as np
import pytest
from shapely.geometry import shape

from spinalatlas.core import io, measure, pipeline, segment, synthetic
from spinalatlas.core.paths import init_workspace, use_workspace

LEVEL = {"fraction_log_sd": 0.25, "min_mass": 0.5}


@pytest.fixture
def ws(tmp_path):
    with use_workspace(init_workspace(tmp_path)) as w:
        yield w


def run(ws, name, **cfg):
    out = ws / "runs" / name
    r = pipeline.run_config({"id": name, "stain": "myelin", "um_per_px": None, "level": LEVEL, "candidates": 2, "min_agreement": 0.7, **cfg}, out)["result"]
    return r, out


@pytest.mark.parametrize("turns", [1, 2, 3])
def test_turned_section_gives_the_same_answer(ws, turns):
    img = synthetic.section("L4_M", "myelin", 3)[0]
    io.imwrite("images/a.png", img)
    io.imwrite("images/b.png", np.ascontiguousarray(np.rot90(img, -turns)))
    a, fa = run(ws, "a", image="images/a.png")
    b, fb = run(ws, "b", image="images/b.png", quarter_turns=turns)
    assert a["level"] == b["level"] and a["regions"] == b["regions"]
    assert (fa / "labels.tif").read_bytes() == (fb / "labels.tif").read_bytes()
    assert json.loads((fb / "contours.geojson").read_text(encoding="utf-8"))["quarter_turns"] == turns


def outline(img):
    s = segment.myelin(img)
    c = max(cv2.findContours(s["gm"], cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)[0], key=cv2.contourArea)[:, 0]
    return c / s["scale"], np.array(s["canal"]) / s["scale"]


def test_hand_contour_and_canal_replace_the_found_ones(ws):
    """Пятно испортило серое вещество: с контуром от человека ответ снова верный."""
    img = synthetic.section("L4_M", "myelin", 3)[0]
    ring, canal = outline(img)
    x, y = canal
    broken = img.copy()
    cv2.circle(broken, (int(x + 330), int(y + 60)), 190, (60, 40, 40), -1)
    io.imwrite("images/a.png", broken)
    (ws / "g.json").write_text(json.dumps({"xy": ring.tolist(), "canal": canal.tolist(), "quarter_turns": 0}), encoding="utf-8")
    bad, _ = run(ws, "bad", image="images/a.png")
    good, out = run(ws, "good", image="images/a.png", gray=str(ws / "g.json"))
    assert bad["level"]["segments"]["L4"] < 0.5 < good["level"]["segments"]["L4"]
    assert good["auto_contour_dice"] < 0.95 and "auto_contour_dice" not in bad
    made = {f["properties"]["name"]: f["properties"]["origin"] for f in json.loads((out / "contours.geojson").read_text(encoding="utf-8"))["features"][:3]}
    assert made == {"cord": "image", "gray_matter": "manual", "canal": "manual"}
    assert "обведено человеком" in (out / "report.html").read_text(encoding="utf-8")


def test_areas_match_the_drawn_section(ws):
    img, truth = synthetic.section("L4_M", "myelin", 3)
    io.imwrite("images/a.png", img)
    r, _ = run(ws, "a", image="images/a.png", um_per_px=4.0, candidates=1)
    want: dict = {}
    for q in truth["regions"]["features"]:
        n = q["properties"]["name"]
        want[n] = want.get(n, 0) + measure.mm2(shape(q["geometry"]).area, 4.0)
    got = {q["name"]: q["area_mm2"] for q in r["regions"]}
    assert r["gray_mm2"] == pytest.approx(sum(want.values()), rel=0.03)
    for n in ("II", "VII", "VIII"):
        assert got[n] == pytest.approx(want[n], rel=0.15), n
    assert "gray_mm2" not in run(ws, "b", image="images/a.png")[0]  # масштаба нет — нет и площадей


def test_marked_neurons_are_counted(ws):
    img, truth = synthetic.section("L5_M", "neun", 11)
    io.imwrite("images/n.png", img)
    pts = [{"x": q["x"], "y": q["y"], "sure": True} for q in truth["neurons"]] + [{"x": 5, "y": 5, "sure": False}]
    (ws / "p.json").write_text(json.dumps({"points": pts}), encoding="utf-8")
    r, out = run(ws, "n", image="images/n.png", stain="neun", points=str(ws / "p.json"), um_per_px=4.0, quarter_turns=0, notes=[])
    assert r["neurons"] == len(pts) - 1
    rows = list(csv.DictReader(open(out / "neurons.csv", encoding="utf-8-sig", newline="")))
    assert {q["source"] for q in rows} == {"manual"} and {q["area_px"] for q in rows} == {""}
    t = next(q for q in r["regions"] if q["region"] == "VII")
    assert t["density_per_mm2"] == pytest.approx(t["neurons"] / t["area_mm2"])
    assert "Плотность" in (out / "report.html").read_text(encoding="utf-8")


def test_empty_picture_says_what_to_do(ws):
    io.imwrite("images/e.png", np.full((600, 800, 3), 200, np.uint8))
    with pytest.raises(segment.NotFound, match="обведите серое вещество вручную|канал"):
        run(ws, "e", image="images/e.png")


def test_smallest_section_fails_clearly_or_works(ws):
    """Co2_M раньше падал с внутренней ошибкой numpy."""
    io.imwrite("images/c.png", synthetic.section("Co2_M", "myelin", 5)[0])
    try:
        run(ws, "c", image="images/c.png")
    except segment.NotFound as e:
        assert "Проверьте" in str(e)
