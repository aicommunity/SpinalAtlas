from pathlib import Path

import numpy as np
import pytest

from spinalatlas.build.outline_sources import excluded_groups, inventory, selection

SHAPES = Path(__file__).resolve().parents[2] / "tools/outline_shapes.npz"


def test_sparc_holdout_excludes_all_regions_of_an_animal():
    with np.load(SHAPES) as z:
        labels, ids = z["cat"], z["id"]
    skip = selection(SHAPES, [3, 5])
    assert skip == ("sparc3L", "sparc5C", "sparc5T")
    remaining = len(labels) - 60 - 30 - 19
    data = inventory(labels, ids, skip, [2] * remaining, [0] * remaining)
    assert data["available"] == {"atlas": 84, "harnie": 152, "sparc1L": 34, "sparc3L": 60, "sparc5C": 30, "sparc5T": 19, "sparc6L": 8}
    assert {q["source"] for q in data["samples"]} == {"atlas", "harnie", "sparc1L", "sparc6L"}
    assert sum(q["optimization"] for q in data["samples"]) == 2 * remaining
    assert not any(q["statistics"] for q in data["samples"])
    assert excluded_groups(["sparc1L", "sparc10L"], [1]) == ("sparc1L",)
    with pytest.raises(ValueError, match="Нет форм"):
        selection(SHAPES, [2])


def test_trace_does_not_silently_truncate_or_conflate_samples():
    with pytest.raises(ValueError):
        inventory(["a", "b"], ["1", "2"], (), [1], [1, 1])
    with pytest.raises(ValueError):
        inventory(["a", "a"], ["1", "1"], (), [1, 2], [1, 3])
