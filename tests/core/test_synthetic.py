import numpy as np
import pytest
from shapely.geometry import shape

from spinalatlas.core import io, neurons, pipeline, segment, synthetic
from spinalatlas.core.paths import init_workspace, use_workspace

LEVEL = {"fraction_log_sd": 0.25, "min_mass": 0.5}


def test_same_seed_same_picture():
    a, b, c = (synthetic.section("L4_M", "neun", s)[0] for s in (1, 1, 2))
    assert (a == b).all() and (a.shape != c.shape or (a != c).any())


NARROW = pytest.mark.xfail(strict=True, reason="известное ограничение: при узкой серой спайке порог и морфология разрывают бабочку, остаётся одна половина")


@pytest.mark.parametrize("position", [pytest.param("C7_M", marks=NARROW), "L4_M", "S1_R"])
def test_myelin_section_is_understood(tmp_path, position):
    img, truth = synthetic.section(position, "myelin", 3)
    s = segment.myelin(img)
    want = shape(truth["gray_matter"]).area
    assert s["gm"].sum() / s["scale"] ** 2 == pytest.approx(want, rel=0.08)
    assert np.hypot(*(np.array(s["canal"]) / s["scale"] - truth["canal_px"])) < 0.02 * img.shape[1]
    with use_workspace(init_workspace(tmp_path)):
        io.imwrite("images/a.png", img)
        r = pipeline.run_config({"id": "s", "image": "images/a.png", "stain": "myelin", "um_per_px": 4.0, "level": LEVEL, "candidates": 3, "min_agreement": 0.7}, tmp_path / "out")
    names = [r["result"]["level"]["best_segment"], *r["result"]["candidates"]]
    assert any(n.startswith(truth["segment"]) for n in names), names


def test_neurons_lie_in_their_regions():
    img, truth = synthetic.section("L5_M", "neun", 5)
    by = {(f["properties"]["name"], f["properties"]["side"]): shape(f["geometry"]) for f in truth["regions"]["features"] if f["properties"]["name"] == "VII"}
    from shapely.geometry import Point
    mine = [q for q in truth["neurons"] if q["region"] == "VII" and q["side"] == "left"]
    assert len(mine) > 50 and all(by["VII", "left"].buffer(1).contains(Point(q["x"], q["y"])) for q in mine)
    dark = neurons.darkness(img)
    assert np.mean([dark[int(q["y"]), int(q["x"])] > 40 for q in truth["neurons"] if q["r_um"] > 9]) > 0.95
