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


def test_stretch_forgives_proportions_but_not_the_shape():
    """Та же форма, но на 15 % шире, остаётся ближайшей; прежняя мера от ширины зависит сильнее."""
    from shapely.affinity import scale

    from spinalatlas.core import atlas
    at = atlas.load()
    ids = list(at)
    ref = [level.from_atlas(v) for v in at.values()]
    wide = level.from_polygon(scale(at["L6_M"]["gray_matter"], 1.18, 1, origin=(0, 0)))
    new, old = level.distance([wide], ref, "iou_stretch")[0], level.distance([wide], ref, "iou_shape")[0]
    k = ids.index("L6_M")
    assert ids[new.argmin()] == "L6_M" and new[k] < 0.85 * old[k]
    same = level.distance([ref[k]], ref, "iou_stretch")[0]
    assert same[k] == 0 and np.delete(same, k).min() > 0.01


def test_promises_are_kept_on_the_other_cat():
    cal = level.load_calibration("iou_stretch")
    assert abs(cal["promised_within_1"] - cal["kept_within_1"]) < 0.05 and cal["sections"] > 100
