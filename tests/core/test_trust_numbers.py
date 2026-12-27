"""Числа на странице «Точность и ограничения» взяты из отчёта о качестве и должны в нём оставаться."""
import json
import re
from pathlib import Path

import pytest

from spinalatlas.core import evals, io, regions
from spinalatlas.core.paths import init_workspace, resolve, use_workspace

ROOT = Path(__file__).resolve().parents[2]


@pytest.mark.skipif(not (ROOT / "frontend/src/pages/Trust.tsx").exists(), reason="нет исходников интерфейса")
def test_numbers_come_from_the_quality_report():
    page = (ROOT / "frontend/src/pages/Trust.tsx").read_text(encoding="utf-8")
    report = (ROOT / "docs/science/quality.md").read_text(encoding="utf-8")
    numbers = [n for row in re.findall(r"numbers: \[([^\]]+)\]", page) for n in re.findall(r"'([^']+)'", row)]
    assert len(numbers) == 8
    for n in numbers:
        assert n in report or n.replace("90 %", "89,9 %") in report, n


@pytest.mark.parametrize("name", ["register", "assign"])
def test_installation_check_ignores_saved_edits_but_edited_check_records_them(tmp_path, monkeypatch, name):
    def probe(cfg, out):
        labels = [r["name"] for r in regions.load("L5_C")]
        return {"CN": labels.count("CN"), "local_config": bool(cfg.get("local_config"))}

    monkeypatch.setitem(evals.CHECKS, name, evals.Check("Проверка", "", probe))
    with use_workspace(init_workspace(tmp_path / "ws")) as ws:
        before = evals.run_check(name, tmp_path / "before")
        (ws / "configs" / f"{name}.yaml").write_text("local_config: true", encoding="utf-8")
        edit = json.loads(resolve("pkg:atlas/regions/L5_C.geojson").read_text(encoding="utf-8"))
        next(f for f in edit["features"] if f["properties"]["name"] == "VII")["properties"]["name"] = "CN"
        changed = resolve("atlas_edits/regions/L5_C.geojson")
        changed.parent.mkdir(exist_ok=True)
        io.write_json(changed, edit)
        saved = changed.read_bytes()
        after = evals.run_check(name, tmp_path / "after")
        assert before["rows"] == after["rows"] and changed.read_bytes() == saved
        assert after["atlas_source"] == "builtin"
        own = evals.run_check(name, tmp_path / "own", edited_atlas=True)
        snapshot = tmp_path / "own" / "atlas_edits.json"
        assert own["atlas_source"] == "edited" and own["atlas_edits_sha256"] == io.sha256(snapshot)
        assert json.loads(snapshot.read_text(encoding="utf-8")) == {"L5_C": edit}
        assert own["rows"][0]["value"] == before["rows"][0]["value"] + 1
        assert own["rows"][1]["value"] is False
        assert probe({}, None)["CN"] == own["rows"][0]["value"] and changed.read_bytes() == saved


def test_snapshot_is_fixed_and_restored_even_on_failure(tmp_path):
    with use_workspace(init_workspace(tmp_path / "ws")):
        original = regions.load("L5_C")
        with pytest.raises(RuntimeError), regions.use_snapshot({}):
            changed = resolve("atlas_edits/regions/L5_C.geojson")
            changed.parent.mkdir(exist_ok=True)
            io.write_json(changed, {"features": []})
            assert regions.load("L5_C") == original
            raise RuntimeError("прерванная проверка")
        assert regions.load("L5_C") == []


def test_external_check_still_uses_workspace_config(tmp_path, monkeypatch):
    monkeypatch.setitem(evals.CHECKS, "stage0", evals.Check("Проверка", "", lambda cfg, run: {"value": cfg["value"]}, "данные лаборатории"))
    with use_workspace(init_workspace(tmp_path / "ws")) as ws:
        assert not evals.available("stage0")
        (ws / "configs" / "stage0.yaml").write_text("value: 42", encoding="utf-8")
        assert evals.available("stage0")
        assert evals.run_check("stage0")["rows"][0]["value"] == 42
        with pytest.raises(ValueError, match="register"):
            evals.run_check("stage0", edited_atlas=True)
