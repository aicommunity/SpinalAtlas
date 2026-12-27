"""Собранный пакет: всё нужное внутри, лишнего и закрытого нет."""
import json
import re
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

import pytest

from spinalatlas._build import info

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture(scope="module")
def wheel(tmp_path_factory):
    out = tmp_path_factory.mktemp("wheel")
    # Сборка не должна забирать старые файлы из build/ или удалять там результаты других проверок.
    src = out / "source"
    shutil.copytree(ROOT / "spinalatlas", src / "spinalatlas", ignore=shutil.ignore_patterns("__pycache__"))
    for name in ("setup.py", "pyproject.toml", "README.md", "LICENSE", "THIRD_PARTY_NOTICES.md"):
        shutil.copyfile(ROOT / name, src / name)
    (src / "spinalatlas" / "build.json").write_text(json.dumps(info()), encoding="utf-8")
    r = subprocess.run([sys.executable, "-I", "-m", "build", "--wheel", "--no-isolation", "--outdir", str(out), str(src)], cwd=out, capture_output=True)
    assert r.returncode == 0, r.stderr.decode("utf-8", "replace")[-2000:]
    assert b"Package would be ignored" not in r.stderr
    with zipfile.ZipFile(next(out.glob("*.whl"))) as z:
        yield z


def test_everything_is_packed(wheel):
    names = set(wheel.namelist())
    src = ROOT / "spinalatlas"
    want = {p.relative_to(ROOT).as_posix() for p in src.rglob("*") if p.is_file() and "__pycache__" not in p.parts} | {"spinalatlas/build.json"}
    assert want == {n for n in names if n.startswith("spinalatlas/")}
    info = next(n for n in names if n.endswith(".dist-info/METADATA")).rpartition("/")[0]
    assert {f"{info}/licenses/LICENSE", f"{info}/licenses/THIRD_PARTY_NOTICES.md"} <= names
    assert {n.split("/")[0] for n in names} == {"spinalatlas", info}


def test_full_build_identity():
    if not (ROOT / ".git").exists():
        pytest.skip("при проверке из архива без Git исходный коммит неизвестен")
    key = info()
    assert re.fullmatch(r"[a-f0-9]{40}", key["full_commit"])
    assert key["commit"] == key["full_commit"][:7]


def test_nothing_private_is_packed(wheel):
    """Лабораторные снимки и внутренние адреса не публикуются."""
    bad = re.compile(rb"K218|K20\b|10\.245\.\d+\.|alexab-unit|CatsBrainData|OneDrive", re.I)
    for n in wheel.namelist():
        assert not re.search(r"K218|K20", n), n
        if not n.endswith((".jpg", ".png", ".onnx")):
            m = bad.search(wheel.read(n))
            assert not m, (n, m)
