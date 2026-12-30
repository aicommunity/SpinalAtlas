"""Versioned profile checks on the bundled geometry only."""

import json

import numpy as np
import pytest

from spinalatlas.core import evidence, report, segments
from spinalatlas.core.section_research import horn, integration, orientation, profile, ventral
from tests.core.test_evidence import _known


def test_independent_rows_and_source_exclusion():
    inputs = _known([139, 199, 210, 230])
    data = evidence.profiles(*inputs, holdout=1)
    pairs, base, learned = inputs[-1], data["base"], data["learned"]
    original = base.copy()
    old = ventral.predict(pairs, base)
    new = profile.predict(pairs, base, learned, holdout=1)
    np.testing.assert_array_equal(new["previous_segment"], old["segment"])
    np.testing.assert_array_equal(base, original)
    np.testing.assert_allclose(new["adjusted"].sum(1), 1)
    assert np.all(new["adjusted"] >= 0)
    np.testing.assert_allclose(new["mass"], new["adjusted"] @ np.eye(5)[horn.DEPT])
    for j in (3, 0, 1, 2):
        i = slice(j, j + 1)
        single = profile.predict(pairs[i], base[i], learned[i], holdout=1)
        for key in ("shape", "previous_segment", "selected", "peak", "segment", "adjusted", "mass"):
            np.testing.assert_allclose(single[key][0], new[key][j], atol=1e-10)
    # This STEP row is present in production, excluded in fold 1.
    _, seen = profile.distances(pairs)
    _, unseen = profile.distances(pairs, holdout=1)
    assert seen[0] == pytest.approx(0) and unseen[0] > 0
    with pytest.raises(ValueError):
        profile.predict(pairs, base, learned, holdout=2)


def test_lumbar_peak_needs_competing_department_margin_and_close_match():
    k = np.array([24, 24, 24, 24, 24, 25])
    p = np.eye(33)[k]
    shape = np.full_like(p, 0.6)
    shape[:, 8] = 0.18
    shape[1, 24] = 0.19
    shape[2, 8] = 0.29
    shape[4, 8] = 0.6
    shape[4, 24] = 0.12
    other = np.array([0.3, 0.3, 0.5, 0.16, 0.3, 0.3])
    f = horn.features(_known([139] * len(k))[-1])
    r = profile.stabilize(p, p, k, f, shape, other)
    assert r["supported"].tolist() == [True, False, False, False, False, False]
    assert r["adjusted"].argmax(1).tolist() == [8, 24, 24, 24, 24, 25]


def test_simulated_profile_conflict_keeps_map_and_raw_gate():
    # Use a public T1 tracing with a deliberately conflicting L4 peak.
    m = _known([293])[-1]
    m[:, 0] &= m[:, 1]
    assert not orientation.alert(m)[0]
    p = np.eye(33)[[24]]
    d = dict(masks=m, base=p, learned=p, valid_geometry=[True], accepted=[True], mass_1=[1.0])
    cfg = {"level": {"age": "adult", "limit": ["L1", "L4"]}, "position": "L4_R"}
    level = {"best_segment": "L4", "refused": False}
    old = integration.hypothesis(d, dict(cfg, research_version=2), level)
    assert old["version"] == 2 and "profile_check" not in old and "profile_weights" not in old
    v3_cfg = dict(cfg, research_version=3)
    new = integration.hypothesis(d, v3_cfg, level)
    assert new["profile_check"] == {"before": "L4", "after": "T1", "shape": "T1", "review": True}
    assert new["segment"] == new["baseline"] == "T1" and new["status"] == "review"
    assert {"profile_review", "department_change", "large_correction", "manual_position", "outside_limit"} <= set(new["reasons"])
    assert new["mass_within_1_baseline"] == 1
    for v in new["profile_weights"].values():
        assert list(v) == list(segments.CAT) and sum(v.values()) == pytest.approx(1)
    assert "Проверка профиля" in report.research(dict(level, research=new))
    assert json.dumps(new, allow_nan=False)
    assert level["best_segment"] == "L4" and cfg["position"] == "L4_R" and p.argmax() == 24
    rejected = integration.hypothesis(dict(d, accepted=[False]), v3_cfg, level)
    assert rejected["status"] == "refused" and "profile_check" not in rejected and "segment" not in rejected


def test_bad_profiles_and_clipped_masks_are_rejected():
    m = _known([199])[-1]
    p = np.eye(33)[[16]]
    for bad in [p * 0, p * np.nan, -p, p[:, :32]]:
        with pytest.raises(ValueError):
            profile.predict(m, p, bad)
        with pytest.raises(ValueError):
            profile.predict(m, p, p, fixed=bad)
    m[0, 1, 0, 80] = True
    with pytest.raises(ValueError):
        profile.predict(m, p, p)
