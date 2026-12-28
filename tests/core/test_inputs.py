"""Всё, что человек сообщил о срезе, доходит до результата: поворот, контур, канал, разметка нейронов, масштаб."""
import csv
import json

import cv2
import numpy as np
import pytest
from shapely.geometry import shape

from spinalatlas.core import io, measure, pipeline, section_edit, segment, synthetic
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
    prior, _ = run(ws, "prior", image="images/a.png", map_version=None)
    good, out = run(ws, "good", image="images/a.png", gray=str(ws / "g.json"))
    assert bad["level"]["refused"] and not bad["candidates"] and not bad["regions"]
    assert not bad["level"]["segments"]
    assert prior["level"]["segments"]["L4"] < 0.5 < good["level"]["segments"]["L4"]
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


def test_neun_all_outside_keeps_empty_regions(ws):
    img, truth = synthetic.section("L5_M", "neun", 11)
    io.imwrite("images/n.png", img)
    gm = shape(truth["gray_matter"])
    points = [{"x": x, "y": y, "sure": True} for x in range(20, 100, 10) for y in range(20, 100, 10)]
    (ws / "p.json").write_text(json.dumps({"points": points}), encoding="utf-8")
    (ws / "g.json").write_text(json.dumps({"xy": list(gm.exterior.coords), "status": "manual"}), encoding="utf-8")
    r, out = run(ws, "n", image="images/n.png", stain="neun", points="p.json", gray="g.json",
                 um_per_px=4.0, quarter_turns=0, notes=[], candidates=1, position="L5_M")
    assert r["outside"] == r["neurons"] == len(points)
    assert r["assigned"] == r["unassigned"] == r["inside"] == 0 and r["sure_share"] is None
    assert "VII" in {q["region"] for q in r["regions"]}
    assert all(q["area_mm2"] > 0 and q["neurons"] == q["density_per_mm2"] == 0 and q["sure"] is None for q in r["regions"])
    assert "вне контура" in (out / "report.html").read_text(encoding="utf-8")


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


def test_known_level_limits_the_choice(ws):
    """Уровень известен из протокола: чужие сегменты не рассматриваются, а выбор программы без ограничения виден."""
    io.imwrite("images/a.png", synthetic.section("L4_M", "myelin", 3)[0])
    free, _ = run(ws, "free", image="images/a.png")
    got, out = run(ws, "held", image="images/a.png", level={**LEVEL, "limit": ["L7", "L6"]})
    assert got["level"]["best_segment"] in ("L6", "L7") and got["level"]["limit"] == ["L6", "L7"]
    assert {k for k, v in got["level"]["segments"].items() if v > 0} == {"L6", "L7"} and sum(got["level"]["segments"].values()) == pytest.approx(1)
    assert got["level"]["unlimited"] == {k: free["level"][k] for k in ("best_segment", "mass_within_1")}
    assert "ограничен человеком: от L6 до L7" in (out / "report.html").read_text(encoding="utf-8")
    assert "limit" not in free["level"] and "position" not in free and "turn_hint" not in free


@pytest.mark.parametrize("stain", ["myelin", "neun"])
def test_chosen_variant_makes_the_map(ws, stain):
    img, truth = synthetic.section("L4_M", stain, 3)
    io.imwrite("images/a.png", img)
    extra = {}
    if stain == "neun":
        (ws / "p.json").write_text(json.dumps({"points": [{"x": q["x"], "y": q["y"], "sure": True} for q in truth["neurons"]]}), encoding="utf-8")
        extra = {"points": str(ws / "p.json"), "quarter_turns": 0, "notes": [], "um_per_px": 4.0}
    free, _ = run(ws, "free", image="images/a.png", stain=stain, candidates=3, **extra)
    other = list(free["candidates"])[1]
    got, out = run(ws, "own", image="images/a.png", stain=stain, candidates=3, position=other, **extra)
    assert list(got["candidates"])[0] == other == got["position"] and set(got["candidates"]) == set(free["candidates"])
    only, _ = run(ws, "only", image="images/a.png", stain=stain, candidates=1, position=other, **extra)
    name, size = ("name", "area") if stain == "myelin" else ("region", "neurons")
    assert {r[name]: r[size] for r in got["regions"]} == {r[name]: r[size] for r in only["regions"]}  # метки — только из выбранного варианта
    assert got["sure_share"] < 1  # но видно, где остальные с ним не согласны
    assert "выбрал человек" in (out / "report.html").read_text(encoding="utf-8")
    if stain == "neun":
        def measurements(table):
            return {r["region"]: (r["neurons"], r["area_share"], r["area_mm2"], r["density_per_mm2"]) for r in table}

        assert measurements(got["regions"]) == measurements(only["regions"])
        assert measurements(free["candidate_regions"][other]) == measurements(only["regions"])
        assert got["measurement_position"] == other
        assert "Разброс по позициям" in (out / "report.html").read_text(encoding="utf-8")
        verify_measurements(got, out)
        base = section_edit.load(out / "contours.geojson", out / "result.json")
        drawn = section_edit.drawing(base)
        drawn["labels"] = [["IV", *label[1:]] if label[0] == "III" else label for label in drawn["labels"]]
        (ws / "edit.json").write_text(json.dumps(drawn), encoding="utf-8")
        edited = ws / "runs" / "edited"
        edited.mkdir()
        cfg = {"id": "edited", "base": "own", "image": "images/a.png", "geometry": out / "contours.geojson",
               "numbers": out / "result.json", "neurons": out / "neurons.csv", "borders": ws / "edit.json",
               "quarter_turns": 0, "um_per_px": 4.0, "min_agreement": 0.7}
        after = section_edit.run(cfg, edited, pipeline.silent)["result"]
        verify_measurements(after, edited)
        assert after["measurement_position"] == other and "III" not in measurements(after["regions"])
        assert next(q for q in after["regions"] if q["region"] == "IV")["manual"]
        assert "Разброс по позициям" in (edited / "report.html").read_text(encoding="utf-8")


def verify_measurements(result, out):
    features = json.loads((out / "contours.geojson").read_text(encoding="utf-8"))["features"]
    with open(out / "neurons.csv", encoding="utf-8-sig", newline="") as f:
        rows = list(csv.DictReader(f))
    assert {q["measurement_position"] for q in rows} == {result["measurement_position"]}
    for state in ("assigned", "outside", "unassigned"):
        assert sum(q["assignment"] == state for q in rows) == result[state]
    assert result["assigned"] + result["outside"] + result["unassigned"] == len(rows)
    assert result["assigned"] == sum(t["neurons"] for t in result["regions"])
    for t in result["regions"]:
        pixels = sum(shape(f["geometry"]).area for f in features
                     if f["properties"].get("candidate") == result["measurement_position"] and f["properties"]["name"] == t["region"])
        assert t["area_mm2"] == pytest.approx(measure.mm2(pixels, result["um_per_px"]))
        assert t["neurons"] == sum(q["region"] == t["region"] for q in rows)


@pytest.mark.parametrize("turns", [0, 1, 2, 3])
def test_program_notices_a_turned_section(ws, turns):
    io.imwrite("images/a.png", np.ascontiguousarray(np.rot90(synthetic.section("L4_M", "myelin", 3)[0], -turns)))
    r, out = run(ws, "a", image="images/a.png")
    assert r.get("turn_hint", 0) == turns
    assert ("Проверьте поворот" in (out / "report.html").read_text(encoding="utf-8")) == bool(turns)


def test_hand_edge_of_the_section(ws):
    """Край среза, обведённый человеком, меняет долю серого вещества."""
    img = synthetic.section("L4_M", "myelin", 3)[0]
    ring, canal = outline(img)
    io.imwrite("images/a.png", img)
    s = segment.myelin(img)
    c = max(cv2.findContours(s["cord"], cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)[0], key=cv2.contourArea)[:, 0] / s["scale"]
    wide = c.mean(0) + (c - c.mean(0)) * 1.1
    (ws / "g.json").write_text(json.dumps({"xy": ring.tolist(), "canal": canal.tolist(), "cord": wide.tolist(), "quarter_turns": 0}), encoding="utf-8")
    a, _ = run(ws, "a", image="images/a.png")
    b, out = run(ws, "b", image="images/a.png", gray=str(ws / "g.json"))
    assert b["fraction"] == pytest.approx(a["fraction"] / 1.21, rel=0.03)
    assert json.loads((out / "contours.geojson").read_text(encoding="utf-8"))["features"][0]["properties"]["origin"] == "manual"
