import numpy as np
import pytest
from shapely.geometry import Polygon

from spinalatlas.core import lyakhov2025 as ly


def test_self_crossing_outline_keeps_both_lobes_or_fails_loudly():
    bow = np.array([(0, 0), (10, 10), (10, 0), (0, 10)], float)  # две доли с общей точкой
    wide = np.array([(0, 0), (10, 6), (10, 0), (0, 6), (0, 3)], float)
    assert Polygon(bow).buffer(0).area < 50.1
    assert ly.outline(bow).area == pytest.approx(50, rel=0.05)
    with pytest.raises(ValueError, match="потерял"):  # доли соединены уже, чем один пиксель
        ly.outline(wide)


@pytest.mark.parametrize("m", list(ly.METRICS))
def test_same_shape_of_other_size_is_closest(m):
    a = Polygon([(0, -1), (0, 1), (1, 2), (2, 1.5), (1.5, 0), (2, -2), (1, -2.5)])
    b = Polygon([(0, -0.3), (0, 0.3), (0.5, 3), (0.9, 3), (0.8, 0), (3, -1), (2, -2)])
    big = Polygon(np.array(a.exterior.coords) * 3)
    d = ly.compare({"x": a}, {"a": [big], "b": [b]}, m)[0]
    assert d[0] < 0.03 < d[1]
