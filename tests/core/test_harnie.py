import numpy as np
import pytest
from shapely.affinity import rotate, scale, translate
from shapely.geometry import Polygon
from shapely.ops import unary_union

from spinalatlas.core import harnie

HALF = Polygon([(0, 0.2), (0.6, 0.5), (1.0, 1.5), (1.6, 1.3), (1.2, 0.2), (1.3, -1.0), (0.7, -1.2), (0.4, -0.3), (0, -0.2)])


def test_upright_recovers_tilt_and_axis():
    whole = unary_union([HALF.buffer(1e-6), scale(HALF, -1, 1, origin=(0, 0)).buffer(1e-6)])
    p, sym, a = harnie.upright(np.array(translate(rotate(whole, -17, origin=(0, 0)), 0.3, -0.2).exterior.coords))
    assert sym > 0.95 and abs(abs(a) - 17) <= 1
    for h in harnie.halves(p).values():
        assert h.intersection(HALF).area / h.union(HALF).area > 0.93


def test_segment_border_is_caudal_edge_of_rootlets():
    att = {"L1_left": {"dorsal": [60, 65, 70]}, "L1_right": {"dorsal": [60, 65, 70]}, "L2_left": {"dorsal": [30, 40, 45]}}
    lab, end = harnie.segments(att, 80)
    assert end == {"L1": 60, "L2": 30}
    assert (lab[79], lab[60], lab[59], lab[30], lab[29]) == ("L1", "L1", "L2", "L2", "")
