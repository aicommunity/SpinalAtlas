import cv2
import numpy as np
import pytest
from shapely.geometry import Polygon, box

from spinalatlas.core import lamina

GRAY = box(0, -1, 1, 1)


def test_regions_share_borders_without_gaps():
    lines = [np.array([(0.03, 0.5), (0.97, 0.5)]), np.array([(0, 0), (1, 0)]),
             np.array([(0.3, -0.6), (0.6, -0.6), (0.6, -0.3), (0.3, -0.3), (0.3, -0.6)])]
    regs, problems = lamina.regions(GRAY, lines, [("I", (0.5, 0.7)), ("II", (0.5, 0.2)), ("VII", (0.1, -0.5)), ("CN", (0.45, -0.45))])
    assert problems == []
    assert sum(r["polygon"].area for r in regs) == pytest.approx(GRAY.area, rel=1e-6)
    area = {r["name"]: r["polygon"].area for r in regs}
    assert area["CN"] == pytest.approx(0.09) and area["VII"] == pytest.approx(0.91)


def test_lines_meeting_near_the_edge_reach_it():
    lines = [np.array([(0, 0.5), (0.97, 0.5)]), np.array([(0, -0.5), (0.97, 0.5)])]
    _, problems = lamina.regions(GRAY, lines, [("I", (0.5, 0.8)), ("II", (0.1, 0.3)), ("III", (0.5, -0.7))])
    assert problems == []


def test_snap_prefers_dashes_to_solid_outline():
    page = np.full((200, 400), 226, np.uint8)
    cv2.line(page, (0, 90), (399, 90), 0, 4)
    for x in range(20, 380, 11):
        cv2.line(page, (x, 100), (x + 6, 100), 30, 1)
    path = lamina.snap(np.array([(100, 30), (100, 370)]), lamina.cost_map(page))
    assert np.abs(path[:, 0] - 100).max() <= 2


def test_unnamed_sliver_joins_neighbour():
    lines = [np.array([(0, 0.5), (1, 0.5)]), np.array([(0.5, 0.5), (0.55, 0.52), (0.6, 0.5)])]
    regs, problems = lamina.regions(GRAY, lines, [("I", (0.5, 0.8)), ("II", (0.5, 0))])
    assert problems == [] and [r["name"] for r in regs].count("?") == 0 and len(regs) == 2
    assert sum(r["polygon"].area for r in regs) == pytest.approx(GRAY.area, rel=1e-4)


def test_open_border_and_missing_name_are_reported():
    lines = [np.array([(0, 0.5), (0.6, 0.5)]), np.array([(0, 0), (1, 0)])]
    _, problems = lamina.regions(GRAY, lines, [("I", (0.5, 0.7)), ("II", (0.5, 0.2))])
    assert any("не замкнута" in p for p in problems) and any("без имени" in p for p in problems)


def test_snap_follows_dashed_curve():
    page = np.full((300, 400), 226, np.uint8)
    x = np.arange(50, 350)
    y = 150 + 40 * np.sin((x - 50) / 50)
    for i in range(0, 290, 11):  # штрихи по 7 px с разрывами
        cv2.polylines(page, [np.round(np.c_[x, y][i:i + 7]).astype(np.int32)], False, 30, 1)
    clicks = np.array([(y[i], x[i]) for i in (0, 75, 150, 225, 285)])
    path = lamina.snap(clicks, lamina.cost_map(page))
    err = [np.min(np.hypot(y - r, x - c)) for r, c in path]
    assert max(err) < 2.5


def test_snap_keeps_small_closed_nucleus():
    page = np.full((200, 200), 226, np.uint8)
    for a in range(0, 360, 40):
        cv2.ellipse(page, (100, 100), (17, 10), 0, a, a + 25, 30, 1)
    path = lamina.snap(np.array([(100, 83), (90, 100), (100, 117), (110, 100)]), lamina.cost_map(page), closed=True)
    assert np.allclose(path[0], path[-1])
    assert Polygon(path).area == pytest.approx(np.pi * 17 * 10, rel=0.12)


def test_px_mm_roundtrip():
    pos = {"mid_px": 600, "zero_px": 500.5, "mm_per_px": 0.006}
    xy = np.array([(0.0, 0.0), (1.2, -0.4)])
    assert lamina.to_mm(lamina.to_px(xy, pos), pos) == pytest.approx(xy)


def test_editor_layers_roundtrip(monkeypatch, tmp_path):
    """Логика редактора без окна: слои, притягивание, проверка, сохранение и повторное открытие."""
    pytest.importorskip("napari")
    from napari.components import ViewerModel

    from spinalatlas.desktop import edit
    pos = {"id": "X", "mid_px": 300, "zero_px": 200.0, "mm_per_px": 0.01, "gray_matter": GRAY}
    monkeypatch.setattr(edit.atlas, "load", lambda *_: {"X": pos})
    monkeypatch.setattr(lamina, "page_image", lambda _: np.full((400, 400), 226, np.uint8))
    monkeypatch.setattr(lamina, "resolve", lambda p: tmp_path / p)
    s = edit.setup(ViewerModel(), "X")
    s["lines"].add_paths([np.array([(200.0, 300.0), (200.0, 200.0)])])
    for n, p in (("I", (150, 250)), ("II", (250, 250))):
        s["labels"].feature_defaults = {"name": n}
        s["labels"].add(np.array([p]))
    edit.snap_all(s)
    assert edit.check(s) == [] and edit.save(s) == []
    again = edit.setup(ViewerModel(), "X")
    lines, _, labels = edit.read(again)
    assert len(lines) == 1 and [n for n, _ in labels] == ["I", "II"]
