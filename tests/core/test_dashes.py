import cv2
import numpy as np
import pytest
from shapely.affinity import scale, translate
from shapely.geometry import LineString, Point, Polygon

from spinalatlas.core import atlas, dashes, lamina, regions, report

POS = {"mm_per_px": 0.01, "mid_px": 350, "zero_px": 250}


def _page():
    """Прямая пунктирная граница, пунктирное кольцо и сплошная выноска."""
    page = np.full((500, 400), 226, np.uint8)
    for x in range(60, 345, 11):
        cv2.line(page, (x, 150), (x + 6, 150), 30, 1)
    for a in range(0, 360, 15):  # шаг около 10 px, как в атласе
        cv2.ellipse(page, (200, 300), (45, 30), 0, a, a + 8, 30, 1)
    cv2.line(page, (100, 380), (150, 420), 30, 1)
    return page


def _pos():
    xy = lamina.to_mm(np.array([(50, 50), (50, 350), (450, 350), (450, 50)], float), POS)
    return {**POS, "gray_matter": Polygon(xy)}


def test_dashes_become_one_line_and_one_ring():
    pos = _pos()
    got = dashes.lines(_page(), pos)
    assert len(got) == 2
    ring = next(g for g in got if np.allclose(g[0], g[-1]))
    line = next(g for g in got if not np.allclose(g[0], g[-1]))
    assert Polygon(ring).area == pytest.approx(np.pi * 0.45 * 0.30, rel=0.06)
    assert LineString(line).length > 2.8 and np.ptp(line[:, 1]) < 0.03
    assert len(lamina.faces(pos["gray_matter"], got)) == 3


def test_every_region_name_has_group_and_colour():
    for n in regions.ORDER:
        assert n in report.COLORS
    assert set(regions.ORDER) - set(regions.A1) == {"LCN", "?"}


def test_all_positions_are_traced_and_cover_grey_matter():
    for pid, pos in atlas.load().items():
        regs = regions.load(pid)
        assert regs, pid
        assert {"I", "II", "III", "IV", "V", "VII", "VIII", "IX", "X"} <= {r["name"] for r in regs}, pid
        assert {r["name"] for r in regs} <= set(regions.ORDER), pid
        assert sum(r["polygon"].area for r in regs) == pytest.approx(pos["gray_matter"].area, rel=0.01), pid


def test_oval_ignores_letters_inside_nucleus():
    page = _page()
    for x in (180, 200, 215):  # буквы внутри кольца
        cv2.line(page, (x, 288), (x, 312), 30, 3)
    pos = _pos()
    gray = Polygon(lamina.to_px(pos["gray_matter"].exterior.coords, pos)[:, ::-1])
    rough = [(160, 300), (170, 282), (200, 274), (230, 282), (240, 300), (230, 320), (200, 326), (170, 320)]
    got = Polygon(dashes.oval(rough, dashes.find(page, gray)))
    assert dashes.oval(rough, []) is None
    want = Point(0, 0).buffer(1)
    want = translate(scale(want, 45, 30), 200, 300)
    assert got.intersection(want).area / got.union(want).area > 0.93


def test_dashes_along_outline_are_found_and_absent_ones_are_not():
    page, pos = np.full((500, 400), 226, np.uint8), _pos()
    cv2.line(page, (50, 50), (50, 450), 0, 3)
    for y in range(100, 250, 10):
        cv2.line(page, (55, y), (55, y + 5), 60, 1)
    got = dashes.along_outline(page, pos, pos["gray_matter"])
    assert len(got) == 1
    line, inside = got[0]
    rc = lamina.to_px(line, pos)[1:-1]
    assert np.abs(rc[:, 1] - 55).max() <= 1.5 and rc[:, 0].min() < 115 and rc[:, 0].max() > 230 and rc[:, 0].max() < 275
    assert pos["gray_matter"].contains(Point(inside))


def test_rebuilding_from_saved_lines_repeats_regions(tmp_path):
    """Правка хранится линиями. Если пересборка даёт другие области, редактор портит атлас при простом сохранении."""
    import shutil

    from spinalatlas.core.paths import RESOURCES
    root = RESOURCES / "atlas"
    shutil.copytree(root / "edits", tmp_path / "edits")
    problems = lamina.rebuild(tmp_path)
    assert len(problems) == 84 and not any(problems.values())
    for p in (tmp_path / "regions").glob("*.geojson"):
        assert p.read_bytes() == (root / "regions" / p.name).read_bytes(), p.stem
