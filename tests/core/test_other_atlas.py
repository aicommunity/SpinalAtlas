"""Программа не привязана к атласу кошки: придуманный атлас с другим числом сегментов проходит весь путь расчёта."""
import json

import pytest

from spinalatlas.core import atlas, io, pipeline, segments, series, summary, synthetic
from spinalatlas.core.paths import RESOURCES, init_workspace, use_workspace
from spinalatlas.tasks.builtin import MyelinParams

LEVEL = {"fraction_log_sd": 0.6, "min_mass": 0.5, "measure": "iou_stretch"}
SHAPES = {"Ш1_M": "C6_M", "Г1_M": "T6_R", "Г2_M": "T10_R", "П1_M": "L4_M", "П2_M": "L6_M"}  # формы взяты у кошки, сегменты придуманы


@pytest.fixture
def dragon(tmp_path):
    root = tmp_path / "дракон"
    (root / "positions").mkdir(parents=True)
    (root / "regions").mkdir()
    rows = {r["id"]: r for r in json.loads((RESOURCES / "atlas/atlas.json").read_text(encoding="utf-8"))["positions"]}
    index = []
    for new, old in SHAPES.items():
        index.append({**rows[old], "id": new, "segment": new.split("_")[0]})
        for d in ("positions", "regions"):
            (root / d / f"{new}.geojson").write_bytes((RESOURCES / "atlas" / d / f"{old}.geojson").read_bytes())
    (root / "atlas.json").write_text(json.dumps({"id": "dragon", "species": "дракон", "source": "придуман", "positions": index}, ensure_ascii=False), encoding="utf-8")
    return root


def test_cat_is_only_the_builtin_atlas():
    a = segments.about()
    assert a["species"] == "кошка" and a["segments"] == segments.SEGMENTS == segments.CAT and len(a["positions"]) == 84


def test_other_atlas_goes_all_the_way(dragon, tmp_path):
    assert segments.about(dragon)["segments"] == ["Ш1", "Г1", "Г2", "П1", "П2"] and list(atlas.load(dragon)) == list(SHAPES)
    with use_workspace(init_workspace(tmp_path / "ws")):
        io.imwrite("images/a.png", synthetic.section("L4_M", "myelin", 3)[0])
        cfg = {"id": "s", "image": "images/a.png", "stain": "myelin", "um_per_px": None, "candidates": 2, "min_agreement": 0.7, "atlas_dir": str(dragon), "name_atlas": True}
        r = pipeline.run_config({**cfg, "level": LEVEL}, tmp_path / "out")["result"]
        near = pipeline.run_config({**cfg, "level": {**LEVEL, "limit": ["Г1", "Г2"]}}, tmp_path / "near")["result"]
    assert r["level"]["best_segment"] == "П1" and set(r["level"]["segments"]) == {"Ш1", "Г1", "Г2", "П1", "П2"} and r["candidates"][0] == "П1_M"
    assert r["atlas"] == {"id": "dragon", "species": "дракон", "source": "придуман"}
    assert near["level"]["limit"] == ["Г1", "Г2"] and near["level"]["best_segment"] in ("Г1", "Г2") and near["level"]["unlimited"]["best_segment"] == "П1"


def test_series_and_summary_follow_the_order_of_the_atlas():
    rows = [{"Ш1_M": 0.1, "Г1_M": 0.8, "П1_M": 0.1}, {"Ш1_M": 0.5, "Г1_M": 0.1, "П1_M": 0.4}]
    got = series.together(rows)
    assert [q["joint"] for q in got] == ["Г1", "П1"] and got[1]["moved"] == 2 and list(got[0]["segments"]) == ["Ш1", "Г1", "П1"]
    s = [{"level": k, "regions": [{"region": "I", "group": "", "share": v}]} for k, v in (("Ш1", 0.1), ("Г1", 0.2), ("П1", 0.4))]
    assert summary.animal(s, "share", "Г1", "П1", order=["Ш1", "Г1", "П1"])["I"]["value"] == pytest.approx(0.3)


def test_position_outside_the_atlas_is_refused():
    assert MyelinParams(image="a.png", position="L4_M").position == "L4_M"
    with pytest.raises(ValueError, match="нет позиции"):
        MyelinParams(image="a.png", position="L9_M")
