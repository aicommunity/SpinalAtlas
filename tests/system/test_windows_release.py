"""Проверки поставки без скачивания моделей, установки и изменения настроек Windows."""
import re
import sys
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from installer.build import runtime_validation

ROOT = Path(__file__).resolve().parents[2]
HERE = ROOT / "installer/tests"


@pytest.mark.parametrize("script", sorted(HERE.glob("*.ps1")), ids=lambda p: p.name)
def test_smoke_helpers_exist_and_target_spinalatlas(script):
    source = script.read_text(encoding="utf-8-sig")
    assert "smartrain" not in source.casefold()
    assert "/compute=" not in source
    for helper in re.findall(r"""Join-Path \$PSScriptRoot ['"]([^'"]+\.(?:py|ps1))""", source):
        assert (HERE / helper).is_file()


def test_preflight_validates_called_files(tmp_path):
    from installer.build import preflight
    preflight.check(ROOT)
    with pytest.raises(FileNotFoundError):
        preflight.check(tmp_path)


def test_upgrade_checks_old_and_unverified_versions():
    source = (HERE / "upgrade_smoke.ps1").read_text(encoding="utf-8-sig")
    for token in ("0.1.0", "409", "species = 'кошка'", "veshchitskii2022-chat", "/points", "/conclusion", "inputs.json", "Get-FileHash"):
        assert token in source


def test_installed_map_preserves_coordinates_and_counts():
    from installer.tests.installed_maps import check_positions
    counts = {"assigned": 2, "unassigned": 1, "outside": 0}
    points = np.array([[10, 10], [20, 20], [30, 30]])
    check_positions(points, points, counts)
    with pytest.raises(ValueError):
        check_positions(points, points + 1, counts)
    with pytest.raises(ValueError):
        check_positions(points, points, counts | {"outside": 1})


def test_inference_requires_localized_nonempty_labels():
    labels = np.zeros((256, 256), np.int32)
    with pytest.raises(RuntimeError):
        runtime_validation.predictions(labels, [[4, 4]])
    labels[29:32, 29:32] = 1
    with pytest.raises(RuntimeError):
        runtime_validation.predictions(labels, [[4, 4]])
    assert runtime_validation.predictions(labels, [[31, 31]])["centers"] == [[30.0, 30.0]]


@pytest.mark.parametrize("profile", ["cpu", "cuda"])
def test_model_loading_and_inference_are_separate(monkeypatch, profile):
    from spinalatlas.core import nets
    from spinalatlas.tasks import get
    defaults = get("cells.segment").params(image="images/check.png")
    labels = np.zeros((256, 256), np.int32)
    labels[29:32, 29:32] = 1
    steps = {}
    device = SimpleNamespace(type=profile)

    def evaluate(*args, **kwargs):
        assert kwargs["diameter"] == defaults.cellpose_size
        assert kwargs["cellprob_threshold"] == defaults.cellpose_prob
        return [labels]

    def stardist(tile, size, prob, weights):
        assert (size, prob) == (defaults.stardist_size, defaults.stardist_prob)
        return labels

    model = SimpleNamespace(net=SimpleNamespace(parameters=lambda: iter([SimpleNamespace(device=device, dtype="test")])), eval=evaluate)
    monkeypatch.setitem(sys.modules, "torch", SimpleNamespace(cuda=SimpleNamespace(is_available=lambda: True, get_device_name=lambda d: "test")))
    monkeypatch.setitem(sys.modules, "cellpose", SimpleNamespace(models=SimpleNamespace(CellposeModel=lambda **kw: model)))
    monkeypatch.setattr(nets, "stardist", stardist)
    monkeypatch.setattr(nets, "find_model", lambda name: name)
    monkeypatch.setattr(runtime_validation, "sample", lambda: (None, [[30, 30]]))

    def check(name, run):
        steps[name] = run()
        return True

    runtime_validation.check_networks(profile, check)
    assert list(steps) == ["расчёт StarDist", "загрузка Cellpose", "расчёт Cellpose"]
    assert steps["расчёт Cellpose"]["count"] == 1
    device.type = "cpu" if profile == "cuda" else "cuda"
    with pytest.raises(RuntimeError, match="вместо"):
        runtime_validation.check_networks(profile, check)
