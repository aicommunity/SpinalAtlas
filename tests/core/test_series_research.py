"""Numerical checks of the physical series model on generated masks."""

import json

import numpy as np
import pytest

from spinalatlas.core.series_research import estimate, observation, prepare


def measurements():
    y, x = np.ogrid[-80:81, -80:81]
    cord = (x / 59) ** 2 + (y / 49) ** 2 <= 1
    k = np.arange(33)
    result = []
    for j, d in enumerate([0.0, 2.0, 6.0, 11.0, 17.0, 27.0, 30.0, 34.0, 42.0, 50.0, 56.0]):
        gray = (((np.abs(x) - 12) / 6) ** 2 + (y / 17) ** 2 <= 1) | ((np.abs(x) <= 14) & (np.abs(y) <= 4))
        gray |= ((np.abs(x) - 17) / 7) ** 2 + ((y - 10) / 6) ** 2 <= 1
        p = np.exp(-0.5 * ((k - 17 + j % 3) / 1.3) ** 2) + 0.18 * np.exp(-0.5 * ((k - 12) / 2.4) ** 2)
        q = np.exp(-0.5 * ((k - 14) / 1.2) ** 2)
        result.append((d, np.stack([gray, cord]), p / p.sum(), q / q.sum(), 3.0 - 0.006 * d, 14.0 - 0.105 * d))
    return result


def test_reproduces_three_prototype_paths():
    # Fixed from the original in-memory prototype on this deterministic,
    # nonuniform grid, without passing any known level into the estimator.
    distances = [d for d, *_ in measurements()]
    records = [prepare(*v) for _, *v in measurements()]
    obs = [observation(r) for r in json.loads(json.dumps(records, allow_nan=False))]
    result = estimate(distances, obs)
    assert " ".join(r["primary"] for r in result) == "T5 T6 T7 T7 T7 T8 T9 T9 T9 T10 T10"
    assert " ".join(r["sparse"] for r in result) == "T3 T3 T4 T4 T5 T6 T6 T6 T7 T8 T9"
    assert " ".join(r["multi"] for r in result) == "T3 T3 T4 T4 T5 T6 T6 T6 T7 T7 T8"
    assert all(r["support"] and r["status"] == "available" for r in result)
    assert result[4]["warnings"] and result[5]["warnings"]
    assert [observation(r)[4].argmax() for r in records[:3]] == [19, 19, 15]
    scaled = [(w * 0.8, g * 1.1, *p) for w, g, *p in obs]
    assert estimate([v + 41.73 for v in distances], scaled) == result


def test_series_input_and_scale_updates():
    _, m, p, q, g, w = measurements()[0]
    saved = prepare(m[None], p[None], q[None], g, w, um_per_px=2.0)
    assert observation(saved, 3.0)[:2] == pytest.approx((w * 2.25, g * 2.25))
    assert saved["gray_mm2"] == g and saved["white_mm2"] == w
    for patch in [{"initial": [0] * 33}, {"learned": [-0.1] * 33}, {"alternative": [[0.0] * 32]}, {"gray_mm2": 0}, {"white_mm2": np.nan}, {"version": 2}]:
        with pytest.raises(ValueError):
            observation({**saved, **patch})
    with pytest.raises(ValueError):
        prepare(m.astype(int), p, q, g, w)
    with pytest.raises(ValueError):
        prepare(m, p[:-1], q, g, w)
    with pytest.raises(ValueError):
        prepare(m, p, q, -1, w)
    m[0, 0, 0] = True
    with pytest.raises(ValueError):
        prepare(m, p, q, g, w)


def test_physical_gaps_are_not_renumbered():
    obs = [observation(prepare(*v)) for _, *v in measurements()[:4]]
    for x in ([0], [1, 2, 2, 4], [1, 2, 2.00001, 4], [1, 3, 2, 4], [-1, 1, 2, 4], [0, 2, 3, np.inf]):
        with pytest.raises((ValueError, ArithmeticError)):
            estimate(x, obs[: len(x)])
    assert all(r["support"] for r in estimate([0, 5, 10, 15], obs))
    missing = estimate([0, 5, 60, 65], obs)
    assert all(not r["support"] and r["warnings"] for r in missing)
    assert all(not r["support"] and r["warnings"] for r in estimate([0, 2], obs[:2]))
