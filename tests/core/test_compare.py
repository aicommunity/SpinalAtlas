import json

import pytest

from spinalatlas.core.compare import compare


def test_versions_are_diagnostic_only(tmp_path):
    a, b = tmp_path / "a", tmp_path / "b"
    for folder in (a, b):
        folder.mkdir()
        (folder / "result.json").write_text('{"level": {"best_segment": "L4"}}')
    (a / "versions.json").write_text(json.dumps({"python": "3.12", "numpy": "2"}))
    (b / "versions.json").write_text(json.dumps({"python": "3.13", "numpy": "2", "torch": "2.5"}))
    diff = compare(a, b)
    assert diff["same"] and diff["numbers"] and diff["complete"]
    assert diff["environment"] == [
        {"what": "python", "a": "3.12", "b": "3.13"},
        {"what": "torch", "a": None, "b": "2.5"},
    ]


@pytest.mark.parametrize("data", [None, "{}", "[1]", "{"])
def test_missing_or_unreadable_results_never_match(tmp_path, data):
    a, b = tmp_path / "a", tmp_path / "b"
    for folder in (a, b):
        folder.mkdir()
        if data:
            (folder / "result.json").write_text(data)
    diff = compare(a, b)
    assert not diff["complete"] and not diff["same"] and not diff["numbers"]
