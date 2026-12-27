"""Карта мотонейронов: файл в ресурсах получен этим же кодом, а области лежат там, где должны."""
import json

import numpy as np
import pytest
import shapely
from shapely.geometry import Polygon

from spinalatlas.build import motor_map
from spinalatlas.core import atlas, regions


@pytest.fixture(scope="module")
def zones():
    d = json.loads(motor_map.OUT.read_text(encoding="utf-8"))["positions"]
    return {k: shapely.union_all([Polygon(r).buffer(0) for r in v["motor"][0]["rings"]]) for k, v in d.items()}


def test_every_position_has_an_area_inside_gray(zones):
    at = atlas.load()
    assert list(zones) == list(at)
    for k, z in zones.items():
        assert 0.02 < z.area < 0.45 * at[k]["gray_matter"].area, k
        assert z.difference(at[k]["gray_matter"].buffer(0.03)).area < 0.02 * z.area, k


def test_areas_agree_with_lamina_nine(zones):
    """Пластина IX в построении не участвовала. Область накрывает её лучше, чем накрыл бы случай."""
    cover, share = [], []
    for k, z in zones.items():
        nine = shapely.union_all([r["polygon"] for r in regions.load(k) if r["name"] in ("IX", "ON", "CoN", "CDN")])
        cover.append(z.intersection(nine).area / nine.area)
        share.append(z.area / atlas.load()[k]["gray_matter"].area if k in ("C7_M", "L7_M") else np.nan)
    assert np.median(cover) > 0.75 and np.nanmax(share) < 0.45


@pytest.mark.parametrize("pid", ["T9_R", "L5_M"])
def test_file_is_made_by_this_code(zones, pid):
    p = {k: motor_map.cells(k) for k in motor_map.near(pid)}
    again = shapely.union_all([Polygon(r).buffer(0) for r in motor_map.position(pid, p)])
    assert again.intersection(zones[pid]).area / again.union(zones[pid]).area > 0.97
