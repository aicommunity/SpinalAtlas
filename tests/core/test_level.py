from itertools import combinations_with_replacement

import numpy as np

from spinalatlas.core import level


def test_monotone_path_is_optimal_and_ordered():
    rng = np.random.default_rng(0)
    for _ in range(20):
        p = rng.random((4, 5))
        got = level.monotone_path(p)
        best = max(combinations_with_replacement(range(5), 4), key=lambda q: sum(np.log(p[i, k] + 1e-9) for i, k in enumerate(q)))
        assert (np.diff(got) >= 0).all() and tuple(got) == best


def test_fraction_prefers_equal_share():
    w = level.fraction_likelihood([0.27], np.array([0.11, 0.27, 0.44]), 0.25)[0]
    assert w.argmax() == 1 and w[1] == 1 and w[0] < 0.01
