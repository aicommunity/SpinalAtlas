"""Собранный пакет: всё нужное внутри, лишнего и закрытого нет."""
import re
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture(scope="module")
def wheel(tmp_path_factory):
    out = tmp_path_factory.mktemp("wheel")
    shutil.rmtree(ROOT / "build", ignore_errors=True)  # иначе setuptools подберёт файлы прошлой сборки
    r = subprocess.run([sys.executable, "-m", "build", "--wheel", "--no-isolation", "--outdir", str(out), str(ROOT)], capture_output=True)
    assert r.returncode == 0, r.stderr.decode("utf-8", "replace")[-2000:]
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


def test_nothing_private_is_packed(wheel):
    """Лабораторные снимки и внутренние адреса не публикуются."""
    bad = re.compile(rb"K218|K20\b|10\.245\.\d+\.|alexab-unit|CatsBrainData|OneDrive", re.I)
    for n in wheel.namelist():
        assert not re.search(r"K218|K20", n), n
        if not n.endswith((".jpg", ".png", ".onnx")):
            m = bad.search(wheel.read(n))
            assert not m, (n, m)
