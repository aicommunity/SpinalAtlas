"""Проверки поставки без скачивания моделей, установки и изменения настроек Windows."""
import hashlib
import json
import re
import shutil
import subprocess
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
    for token in ("$frozen.schema -eq 1", "$reportHash", "$inputHash", "$current.params.specimen.uid", "$current.params.specimen.sha256"):
        assert token in source
    for action in ("map", "repeat", "again"):
        assert f'Confirm-Unverified "$jobUrl/{action}"' in source


@pytest.mark.skipif(sys.platform != "win32", reason="Windows PowerShell 5.1")
def test_setup_arguments_round_trip(tmp_path):
    args = ["-c", "import sys; sys.exit(0 if len(sys.argv)==4 else 3)", "/quiet", "/noarp", "/dir=C:\\Trial Path"]
    options = tmp_path / "arguments.json"
    options.write_text(json.dumps(args), encoding="utf-8")
    receipt = tmp_path / "setup.json"
    subprocess.run([
        "powershell.exe", "-NoProfile", "-File", HERE / "run_setup_smoke.ps1",
        "-SetupPath", sys.executable, "-ArgumentsFile", options, "-ReportFile", receipt,
    ], check=True, timeout=30)
    result = json.loads(receipt.read_text(encoding="utf-8-sig"))
    assert result["exit_code"] == 0
    assert result["arguments"] == args


@pytest.mark.skipif(sys.platform != "win32", reason="Windows PowerShell 5.1")
@pytest.mark.parametrize("exit_code", [0, 7])
def test_vm_check_respects_exit_code_with_stderr(tmp_path, exit_code):
    # Substitute both child checks. No real setup, admin rights or network changes.
    bundle, evidence = tmp_path / "test bundle", tmp_path / "test evidence"
    bundle.mkdir()
    report = json.dumps(dict(version="0.0.1", commit="a" * 40, variants=["lite", "client", "full", "full-cpu"], files=[])).encode()
    (bundle / "build-report.json").write_bytes(report)
    (bundle / "SHA256SUMS.txt").write_text(hashlib.sha256(report).hexdigest() + "  build-report.json\n")
    runner = tmp_path / "vm_check.ps1"
    shutil.copyfile(HERE / runner.name, runner)
    for name in ("action_policy_smoke", "vcredist_smoke"):
        (tmp_path / f"{name}.ps1").write_text(
            "param($SetupPath, $ScratchDirectory)\n"
            "if (-not (Test-Path -LiteralPath $ScratchDirectory)) { exit 9 }\n"
            f"[Console]::Error.WriteLine('warning'); exit {exit_code}\n"
        )
    run = subprocess.run([
        "powershell.exe", "-NoProfile", "-File", runner,
        "-Bundle", bundle, "-Evidence", evidence, "-Case", "Prerequisites",
    ], timeout=60)
    case = next(evidence.glob("*/case.json"))
    record = json.loads(case.read_text(encoding="utf-8-sig"))
    assert (run.returncode == 0) == (exit_code == 0)
    assert record["status"] == ("failed" if exit_code else "passed")
    assert [s["exit"] for s in record["steps"]] == ([7] if exit_code else [0, 0])
    assert b"warning" in (case.parent / "action_policy_smoke.ps1.log.err").read_bytes()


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
