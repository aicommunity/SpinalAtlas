"""Серия и сводка: порядок исправляет одиночную ошибку, животное считается один раз, плотность — по всей площади."""
import csv
import io as stdio

import numpy as np
import pytest

from spinalatlas.core import io, series, summary
from spinalatlas.core.segments import SEGMENTS


def peak(seg, other=None, share=0.0):
    """Вероятности позиций: пик в сегменте seg и ложный пик в other."""
    ids = [f"{s}_{p}" for s in SEGMENTS for p in "RMC"]
    p = {i: 1e-4 for i in ids}
    p[f"{seg}_M"] = 1 - share
    if other:
        p[f"{other}_M"] = share
    t = sum(p.values())
    return {k: v / t for k, v in p.items()}


def test_order_fixes_a_single_mistake():
    got = series.together([peak("L3"), peak("C6", "L4", 0.45), peak("L5"), peak("L6")])
    assert [q["own"] for q in got] == ["L3", "C6", "L5", "L6"] and [q["joint"] for q in got] == ["L3", "L4", "L5", "L6"]
    assert got[1]["moved"] == SEGMENTS.index("L4") - SEGMENTS.index("C6") and got[0]["moved"] == 0
    assert got[1]["joint_probability"] == pytest.approx(0.45, abs=0.01) and len(got[0]["segments"]) == len(SEGMENTS)
    assert series.together([]) == []


def test_series_never_reinstates_a_forbidden_position():
    first = {"L4_M": 0.0, "L5_M": 1.0}
    with pytest.raises(ValueError, match="поряд.*2"):
        series.together([first, {"L4_M": 1.0, "L5_M": 0.0}])
    got = series.together([first, {"L4_M": 1.0, "L5_M": 1e-60}])
    assert [r["position"] for r in got] == ["L5_M", "L5_M"]
    assert got[1]["joint_probability"] == 1e-60


def test_manual_position_obeys_protocol_before_execution():
    from spinalatlas.tasks.builtin import MyelinParams, NeuronParams

    for params in (MyelinParams, NeuronParams):
        inputs = {"image": "x.jpg", **({"cells": "cells.npz"} if params == NeuronParams else {})}
        with pytest.raises(ValueError, match="C3_M.*L4"):
            params(**inputs, level_from="L4", level_to="L4", position="C3_M", candidates=1)
        params(**inputs, level_from="L6", level_to="L4", position="L5_M")


def test_position_must_be_allowed_and_traced(monkeypatch):
    from spinalatlas.core import pipeline

    monkeypatch.setattr(pipeline.regions, "load", lambda i, *args: [1] if i == "C3_M" else None)
    weights = {"C3_M": 0.0, "L4_M": 1.0}
    cfg = {"level": {"limit": ["L4", "L4"]}, "candidates": 1}
    with pytest.raises(ValueError, match="C3_M.*L4"):
        pipeline.pick(["L4_M", "C3_M"], weights, {**cfg, "position": "C3_M"}, {})
    with pytest.raises(ValueError, match="обвод"):
        pipeline.pick(["L4_M", "C3_M"], weights, cfg, {})


def section(level, *regions, **kw):
    rows = [{"region": n, "group": g, "neurons": c, "area_mm2": a, "share": 0.1, "density": c / a if a else None, "manual": False} for n, g, c, a in regions]
    return {"project": "П", "animal": "1", "animal_group": "контроль", "name": "с", "order": 1, "level": level, "stain": "neun", "job": "j", "build": "b", "regions": rows, **kw}


def test_density_of_an_animal_is_all_cells_over_all_area():
    s = [section("L4", ("VIII", "вентральный рог", 10, 1.0), ("IX", "вентральный рог", 30, 1.0)), section("L6", ("VIII", "вентральный рог", 90, 3.0)), section("C5", ("VIII", "вентральный рог", 999, 1.0))]
    d = summary.animal(s, "density", "L1", "L7")
    assert d["VIII"] == {"value": 25.0, "sections": 2}  # (10 + 90) / (1 + 3), а не среднее 10 и 30
    assert summary.animal(s, "density", "L1", "L7", grouped=True)["вентральный рог"]["value"] == pytest.approx(130 / 5)
    assert summary.animal(s, "neurons", "L7", "L1")["VIII"] == {"value": 50.0, "sections": 2}  # границы можно назвать в любом порядке
    assert summary.animal([section("L4", ("VIII", "x", 10, None))], "density") == {}  # без масштаба плотности нет


def test_zero_missing_and_absent_region_are_distinct():
    first = section("L4", ("VIII", "x", 10, 1.0))
    empty = section("L5", ("VIII", "x", 0, 1.0))
    missing = section("L5", ("VIII", "x", 0, None))
    absent = section("L5", ("IX", "x", 5, 1.0))
    assert summary.animal([first, empty], "density")["VIII"] == {"value": 5.0, "sections": 2}
    assert summary.animal([first, missing], "density")["VIII"] == {"value": 10.0, "sections": 1, "missing": 1}
    assert summary.animal([first, absent], "density")["VIII"] == {"value": 10.0, "sections": 1}
    rows = list(csv.DictReader(stdio.StringIO(summary.table([empty, missing]).lstrip("\ufeff"))))
    assert float(rows[0]["density_per_mm2"]) == 0 and rows[1]["density_per_mm2"] == ""


def test_long_table_opens_in_excel():
    text = summary.table([section("L4", ("VIII", "вентральный рог", 10, 1.23456789), ("X", "центральная область", None, None))])
    rows = list(csv.DictReader(stdio.StringIO(text.lstrip("\ufeff"))))
    assert text.startswith("\ufeff") and [r["region"] for r in rows] == ["VIII", "X"]
    assert rows[0]["area_mm2"] == "1.234568" and rows[1]["neurons"] == "" and rows[0]["animal_group"] == "контроль"


def test_results_of_both_stains_become_the_same_rows():
    a = summary.regions({"regions": [{"name": "VII", "area": 0.2, "area_mm2": 1.0, "sure": 1}]})[0]
    b = summary.regions({"regions": [{"region": "VII", "neurons": 5, "area_share": 0.2, "area_mm2": 1.0, "density_per_mm2": 5}, {"region": "вне серого вещества", "neurons": 3}]})
    assert a["share"] == b[0]["share"] == 0.2 and a["neurons"] is None and len(b) == 1


def test_summary_exports_measurement_position_and_profile_status():
    result = {"measurement_position": "L5_M", "density_status": "no_scale",
              "regions": [{"region": "VII", "neurons": 0, "area_share": 0.2, "sure": None}]}
    s = section("L5", regions=summary.regions(result), assigned=0, unassigned=1, outside=20)
    row, = csv.DictReader(stdio.StringIO(summary.table([s]).lstrip("\ufeff")))
    assert row["measurement_position"] == "L5_M" and row["density_status"] == "no_scale"
    assert row["neurons"] == row["section_assigned"] == "0" and row["sure"] == row["density_per_mm2"] == ""
    assert row["section_unassigned"] == "1" and row["section_outside"] == "20"


def test_scale_is_read_only_from_a_microscope(tmp_path):
    import tifffile
    img = np.zeros((20, 30), np.uint8)
    tifffile.imwrite(tmp_path / "ij.tif", img, imagej=True, resolution=(1 / 0.65, 1 / 0.65), metadata={"unit": "um"})
    tifffile.imwrite(tmp_path / "ome.ome.tif", img, metadata={"axes": "YX", "PhysicalSizeX": 0.5, "PhysicalSizeXUnit": "µm"})
    tifffile.imwrite(tmp_path / "cm.tif", img, resolution=(4000, 4000), resolutionunit="CENTIMETER")
    tifffile.imwrite(tmp_path / "dpi.tif", img, resolution=(300, 300), resolutionunit="INCH")
    tifffile.imwrite(tmp_path / "none.tif", img)
    (tmp_path / "bad.tif").write_bytes(b"not a tiff")
    got = {n: io.tiff_scale(tmp_path / f"{n}.tif") for n in ("ij", "ome.ome", "cm", "dpi", "none", "bad")}
    assert got["ij"] == pytest.approx(0.65, rel=1e-4) and got["ome.ome"] == pytest.approx(0.5) and got["cm"] == pytest.approx(2.5)
    assert got["dpi"] is None and got["none"] is None and got["bad"] is None
