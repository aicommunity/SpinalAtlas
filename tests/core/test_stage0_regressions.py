"""Регрессионные тесты для численных, геометрических и ресурсных исправлений Этапа 0."""
from __future__ import annotations

import numpy as np
import pytest
from shapely.geometry import Polygon

from spinalatlas.core import lamina, level, neurons, orient, outline, pipeline, regions, segment


def test_level_shift_no_wraparound():
    """Вертикальный сдвиг в _iou_distance и _stretch_distance не должен переносить край маски на противоположную сторону."""
    a = np.zeros((1, level.H, level.W), bool)
    b = np.zeros((1, level.H, level.W), bool)
    a[0, 0:6, 40:60] = True
    b[0, level.H - 6:level.H, 40:60] = True
    assert level._iou_distance(a, b)[0, 0] == pytest.approx(1.0)
    assert level._stretch_distance(a, b)[0, 0] >= 1.0


def test_level_empty_and_zero_guards():
    """Пустые маски и нулевые моменты Hu не приводят к делению на ноль и NaN в distance/scores."""
    empty = level._features(0.0, 0.0, lambda s: np.zeros((level.H * level.Z, level.W * level.Z), np.uint8))
    assert np.isnan(empty["fraction"])
    assert level.distance([empty], [empty], "iou_shape")[0, 0] == pytest.approx(1.0)
    assert np.isfinite(level.distance([empty], [empty], "hu")[0, 0])
    sc = level.scores(empty, [empty, empty], ("hu",))
    assert np.isfinite(sc).all()


def test_conditional_age_logsumexp_no_underflow():
    """Экстремальная доля серого вещества в возрастной ветке _conditional не обнуляет веса."""
    shape = np.array([0.2, 0.3, 0.5], float)
    ref = np.array([0.1, 0.2, 0.3], float)
    usual = {"log_shift": 0.0, "log_sd": 0.01}
    p = pipeline._conditional(shape, 0.99, ref, usual, 0.6, np.ones(3, bool))
    assert np.isfinite(p).all() and p.sum() == pytest.approx(1.0)
    assert p.argmax() == 2


def test_orient_better_edge_cases():
    assert orient._better([float("nan")] * 4) == 0
    assert orient._better([float("nan"), 0.4, 0.2, 0.5]) == 2
    assert orient._better([0.2, 0.0, 0.3, 0.4]) == 1
    assert orient._better([0.0, 0.0, 0.3, 0.4]) == 0
    assert orient.from_ring(np.zeros((5, 2)), []) == 0


def test_outline_and_segment_guards():
    empty = np.zeros((40, 40), np.uint8)
    ax = outline.Axis(empty)
    assert ax.same == 0.0
    assert outline.judge(empty, empty) is None

    # no_tongue при ax.x < 3 не должен делать отрицательный срез
    left_edge = np.zeros((60, 60), np.uint8)
    left_edge[10:50, 0:4] = 1
    out = outline.no_tongue(left_edge, 10.0)
    assert out.shape == left_edge.shape

    # canal при малой ширине wide не делит на ноль
    img = np.full((60, 60, 3), 120, np.uint8)
    j = {"axis": outline.Axis(left_edge), "bridge": (10, 40), "canal": (2.0, 25.0)}
    assert outline.canal(img, left_edge, j, 10.0) is None

    # segment._clear и canal на однородных/пустых данных
    assert segment._clear(img, left_edge, (2.0, 25.0), 10.0) is False
    assert segment._clear(img, empty, (0.0, 0.0), 0.0) is False
    assert segment.canal(img, empty) is None

    # segment.neun с < 7 клетками выбрасывает NotFound вместо IndexError
    with pytest.raises(segment.NotFound):
        segment.neun(np.array([[10.0, 10.0], [20.0, 20.0]]), (100, 100))


def test_regions_dice_and_lamina_empty_guards():
    empty_poly = Polygon()
    unit = Polygon([(0, 0), (1, 0), (1, 1), (0, 1)])
    assert regions.dice(empty_poly, empty_poly) == 0.0
    assert regions.dice(unit, unit) == pytest.approx(1.0)
    regs, probs = lamina.regions(empty_poly, [], [])
    assert regs == [] and isinstance(probs, list)


def test_neurons_labeled_centers_sparse_and_empty():
    empty = np.zeros((50, 60), np.int32)
    xy, n, ids = neurons.labeled_centers(empty)
    assert xy.shape == (0, 2) and len(n) == 0 and len(ids) == 0

    lab = np.zeros((50, 60), np.int32)
    lab[10:14, 20:24] = 2
    lab[30:32, 40:46] = 7
    xy, n, ids = neurons.labeled_centers(lab)
    assert ids.tolist() == [2, 7]
    assert n.tolist() == [16, 12]
    assert np.allclose(xy[0], [21.5, 11.5])
    assert np.allclose(xy[1], [42.5, 30.5])


def test_neurons_contrast_reuses_darkness():
    img = np.random.default_rng(7).integers(30, 220, (80, 100, 3), np.uint8)
    dark = neurons.darkness(img)
    assert neurons.contrast(img) == pytest.approx(neurons.contrast(img, dark=dark))
