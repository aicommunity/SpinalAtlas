"""Режим Б: границы на срезе. Нетронутое остаётся как было, сдвинутое меняет площади, незамкнутое называется."""
import json

import numpy as np
import pytest
from shapely.geometry import LineString, box, shape
from shapely.ops import unary_union

from spinalatlas.core import io, pipeline, section_edit, synthetic
from spinalatlas.core.paths import init_workspace, use_workspace

LEVEL = {"fraction_log_sd": 0.25, "min_mass": 0.5}


@pytest.fixture(scope="module", params=["L6_M", "T8_R", "C6_M"])
def base(request, tmp_path_factory):
    with use_workspace(init_workspace(tmp_path_factory.mktemp("ws"))) as ws:
        io.imwrite("images/a.png", synthetic.section(request.param, "myelin", 5)[0])
        out = ws / "runs" / "a"
        pipeline.run_config({"id": "а", "stain": "myelin", "um_per_px": None, "level": LEVEL, "candidates": 2, "min_agreement": 0.7, "image": "images/a.png"}, out)
        yield section_edit.load(out / "contours.geojson", out / "result.json"), out, ws


def areas(regs):
    out: dict = {}
    for r in regs:
        out[r["name"]] = out.get(r["name"], 0) + r["polygon"].area
    return out


def test_untouched_map_is_the_same_map(base):
    b, out, _ = base
    d = section_edit.drawing(b)
    r = section_edit.build(b, d["lines"], d["labels"])
    assert r["problems"] == [] and not r["changed"] and r["manual_share"] == 0 and {q["origin"] for q in r["regions"]} == {"atlas"}
    fs = json.loads((out / "contours.geojson").read_text(encoding="utf-8"))["features"]
    was = areas({"name": f["properties"]["name"], "polygon": shape(f["geometry"])} for f in fs if f["properties"].get("candidate") == b.main)
    whole = sum(h.outline.area for h in b.halves)
    now = areas(r["regions"])
    assert sum(now.values()) == pytest.approx(whole, rel=4e-3)  # ни щелей, ни перекрытий
    for n, a in was.items():
        assert abs(now[n] - a) < 0.025 * whole, n


def shifted(d, name_a, name_b, b, dy):
    """Сдвигает границу между двумя пластинами слева: находит линию, у которой по бокам эти области."""
    made = section_edit.build(b, d["lines"], d["labels"])["regions"]
    near = {n: [q["polygon"].buffer(2) for q in made if q["name"] == n and q["side"] == "left"] for n in (name_a, name_b)}
    k = max(range(len(d["lines"])), key=lambda i: min(max((LineString(d["lines"][i]).intersection(p).length for p in near[n]), default=0) for n in near))
    lines = [list(map(list, q)) for q in d["lines"]]
    lines[k] = [lines[k][0], *([x, y + dy] for x, y in lines[k][1:-1]), lines[k][-1]]
    return lines, k


def test_moved_border_changes_only_its_neighbours(base):
    b, _, _ = base
    d = section_edit.drawing(b)
    lines, k = shifted(d, "III", "IV", b, 6)
    before, r = section_edit.build(b, d["lines"], d["labels"]), section_edit.build(b, lines, d["labels"])
    assert r["problems"] == [] and r["changed"] and 0 < r["manual_share"] < 0.4
    a, c = areas(before["regions"]), areas(r["regions"])
    assert c["III"] > a["III"] and c["IV"] < a["IV"]  # граница ушла вниз
    assert sum(c.values()) == pytest.approx(sum(a.values()), rel=1e-6)
    same = [n for n in a if n not in ("III", "IV") and abs(c[n] - a[n]) < 1e-6 * sum(a.values())]
    assert len(same) >= len(a) - 4
    assert {q["name"] for q in r["regions"] if q["origin"] == "manual"} >= {"III", "IV"}
    assert [q["origin"] for q in r["borders"]].count("manual") == 1


def test_open_border_is_named(base):
    b, _, _ = base
    d = section_edit.drawing(b)
    _, k = shifted(d, "III", "IV", b, 6)
    r = section_edit.build(b, [q for i, q in enumerate(d["lines"]) if i != k], d["labels"])
    assert r["changed"] and any(t.startswith("слева") and "III" in t and "IV" in t for t in r["problems"]) and len(r["spots"]) == 1


def test_renamed_region_is_marked_as_human(base):
    b, _, _ = base
    d = section_edit.drawing(b)
    labels = [["IV", *q[1:]] if q[0] == "III" else q for q in d["labels"]]
    r = section_edit.build(b, d["lines"], labels)
    assert r["changed"] and r["manual_share"] == 0 and "III" not in areas(r["regions"])
    assert {q["name"] for q in r["regions"] if q["origin"] == "manual"} == {"IV"}


def test_line_belongs_to_its_half(base):
    b, _, _ = base
    for n, h in enumerate(b.halves):
        assert all(section_edit._side(b, np.array(q)) == n for q in h.simple)
        assert all(section_edit._side(b, np.array([q[1:]])) == n for q in h.labels)


def test_neun_border_only_moves_the_swept_area(tmp_path):
    """По краю карты есть неприсвоенная полоса. Перенос одной линии не должен заполнять её."""
    initial = {"III": box(1, 1, 80, 119), "IV": box(80, 1, 130, 119), "V": box(130, 1, 199, 119)}
    fs = [pipeline.feat(box(0, 0, 200, 120), name="half", side="left")]
    fs += [pipeline.feat(p, name=n, origin="atlas", side="left", candidate="L4_R") for n, p in initial.items()]
    geom, nums = tmp_path / "geometry.json", tmp_path / "numbers.json"
    io.write_json(geom, {"features": fs})
    io.write_json(nums, {"neurons": 3, "candidates": {"L4_R": 1.0}, "measurement_position": "L4_R"})
    b = section_edit.load(geom, nums)
    d = section_edit.drawing(b)
    untouched = section_edit.build(b, **d)
    assert not untouched["changed"] and not untouched["problems"]
    assert areas(untouched["regions"]) == {n: p.area for n, p in initial.items()}
    for r in untouched["regions"]:
        assert r["polygon"].equals(initial[r["name"]])
    i = next(i for i, line in enumerate(d["lines"]) if all(x == 80 for x, _ in line))
    line = d["lines"][i]
    d["lines"][i] = [line[0], [88, 60], line[-1]]
    edited = section_edit.build(b, **d)
    assert edited["changed"] and not edited["problems"]
    got = {n: unary_union([r["polygon"] for r in edited["regions"] if r["name"] == n]) for n in initial}
    assert got["V"].equals(initial["V"])
    assert got["III"].area > initial["III"].area and got["IV"].area < initial["IV"].area
    assert got["III"].union(got["IV"]).symmetric_difference(initial["III"].union(initial["IV"])).area < 1e-8
    assert got["III"].intersection(got["IV"]).area == 0
    assert {q["name"] for q in edited["regions"] if q["origin"] == "manual"} == {"III", "IV"}


def test_neun_rounding_sliver_is_not_a_manual_border():
    def drawing(x):
        return [{"name": "V", "side": "left", "polygon": box(0, 0, x, 20)},
                {"name": "VI", "side": "left", "polygon": box(x, 0, 60, 20)}]
    original = drawing(30)
    edited = section_edit._local_edit(original, drawing(30), drawing(30 + 1e-7))
    assert {q["origin"] for q in edited} == {"atlas"}
    assert areas(edited) == areas(original)
