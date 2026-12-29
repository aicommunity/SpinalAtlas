"""Автономный комплект Full CPU проверяется отдельно от общего каталога сборки."""
import hashlib
import importlib
import io
import json
import shutil
import sys
import zipfile
from pathlib import Path

import pytest

pytestmark = pytest.mark.skipif(sys.version_info < (3, 11), reason="скрипты сборки используют tomllib из Python 3.11+")
BUILD = Path(__file__).resolve().parents[2] / "installer/build"


@pytest.fixture
def release(monkeypatch):
    monkeypatch.syspath_prepend(str(BUILD))
    return importlib.import_module("candidate")


def test_cpu_lock_uses_cpu_builds(release):
    packages = dict(key.split("==") for key in release.locks.read_lock("cpu"))
    assert packages["torch"].endswith("+cpu")
    assert packages["torchvision"].endswith("+cpu")
    assert not any(name.startswith("nvidia-") for name in packages)


@pytest.mark.parametrize("variants", [["full-cpu"], ["full-cpu", "full", "lite", "client"], ["lite", "full-cpu"]])
def test_offline_cpu_is_self_contained(release, tmp_path, monkeypatch, variants):
    make = release.make_payload
    expected = {"cpu"} if variants == ["full-cpu"] else {"client", "cpu", "cuda"}
    assert set(make.profiles_for(variants)) == expected

    def wheel(name, size):
        path = tmp_path / (name + "-py3-none-any.whl")
        with zipfile.ZipFile(path, "w") as archive:
            archive.writestr("lib.py", name.encode() + b"x" * size)
        return path

    app = wheel("spinalatlas-1", 10)
    wheels = {p: wheel(f"torch-1+{p}", 5000 if p == "cuda" else 10) for p in expected}
    tools = [BUILD / "runtime_validation.py", *(make.locks.lock_path(p) for p in expected)]
    monkeypatch.setattr(make.locks, "verify", lambda p: [wheels[p]])
    monkeypatch.setattr(make.locks, "urls", lambda p: {wheels[p].name: "https://example.invalid/test"})
    monkeypatch.setattr(make.version_mod, "build_id", lambda: "g000000000000")
    monkeypatch.setattr(make, "ARTIFACT_CACHE", tmp_path)
    manifest = make.load_manifest()
    manifest["release"]["part_limit_bytes"] = 1300
    monkeypatch.setattr(make, "EMBED_LIMIT", 2000)
    for key in ("python", "vcredist", "cellpose"):
        artifact = manifest[key]
        path = tmp_path / key
        path.write_bytes(key.encode() * (400 if key == "cellpose" else 1))
        artifact.update(file=key, size=path.stat().st_size, sha256=release.sha256(path))
    monkeypatch.setattr(make, "load_manifest", lambda: manifest)
    made = make.build("1", app, tmp_path / "docs", tools, tmp_path, variants)
    cpu = made["full-cpu"]
    data = json.loads(cpu["manifest"].read_bytes())
    assert data["distribution_type"] == "full-cpu"
    assert set(data["profiles"]) == {"cpu"}
    assert data["profiles"]["cpu"]["download_bytes"] == 0
    assert {row["file"] for row in data["artifacts"] if row["kind"] == "wheel"} == {app.name, wheels["cpu"].name}
    parts = {p.name for p in cpu["parts"]}
    assert len(parts) == 3 and all(name.startswith("cellpose-") for name in parts)
    if "full" in variants:
        assert parts < {p.name for p in made["full"]["parts"]}
        assert not made["client"]["parts"]
    if "lite" in variants:
        lite = json.loads(made["lite"]["manifest"].read_bytes())
        assert not made["lite"]["parts"]
        assert any(row["sources"] for row in lite["artifacts"])
        expected_download = sum((tmp_path / name).stat().st_size for name in ("python", "cellpose")) + wheels["cpu"].stat().st_size
        assert lite["profiles"]["cpu"]["download_bytes"] == expected_download
        assert parts == {p["file"] for row in lite["artifacts"] if row["file"] == "cellpose" for p in row["mirror_parts"]}

    # Копируем только файлы из списка отчёта, без настоящего EXE используем его встроенный ZIP.
    isolated = tmp_path / "isolated"
    isolated.mkdir()
    portable = release.offline_files(cpu["bundle"], data)
    assert set(portable) == {cpu["bundle"].name, *parts}
    for name in portable:
        source = cpu["bundle"] if name == cpu["bundle"].name else tmp_path / "parts" / name
        shutil.copyfile(source, isolated / name)
    with zipfile.ZipFile(isolated / cpu["bundle"].name) as archive:
        assert set(archive.namelist()) == {row["embedded_entry"] for row in data["artifacts"] if row.get("embedded_entry")}
        for row in data["artifacts"]:
            if row["full_parts"]:
                raw = b"".join((isolated / p["file"]).read_bytes() for p in row["full_parts"])
            else:
                raw = archive.read(row["embedded_entry"])
            assert hashlib.sha256(raw).hexdigest() == row["sha256"]
            if row["kind"] == "runtime-tools":
                with zipfile.ZipFile(io.BytesIO(raw)) as runtime:
                    assert set(runtime.namelist()) == {"runtime_validation.py", "cpu.lock"}

    model = next(row for row in data["artifacts"] if row["kind"] == "model")
    for bad in ({"sources": ["https://example.invalid/"]}, {"profiles": ["cpu", "cuda"]}, {"full_parts": model["full_parts"][:-1]}):
        broken = {**data, "artifacts": [model | bad]}
        with pytest.raises(ValueError, match="автономного"):
            release.offline_files(cpu["bundle"], broken)
