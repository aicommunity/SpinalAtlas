"""Проверка сборки автономных дельта-обновлений update-cpu и update-cuda."""
import hashlib
import importlib
import io
import json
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


def _make_wheel(folder: Path, name: str, version: str, size: int = 10) -> Path:
    safe = name.replace("-", "_")
    path = folder / f"{safe}-{version}-py3-none-any.whl"
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr(f"{safe}/__init__.py", (f"{name}=={version}\n").encode() + b"x" * size)
    return path


def _setup_fake_manifest(release, tmp_path: Path, monkeypatch, *, part_limit: int = 1300, embed_limit: int = 2000):
    make = release.make_payload
    monkeypatch.setattr(make.version_mod, "build_id", lambda: "g111111111111")
    monkeypatch.setattr(make, "ARTIFACT_CACHE", tmp_path)
    monkeypatch.setattr(make, "EMBED_LIMIT", embed_limit)
    manifest = make.load_manifest()
    manifest["release"]["part_limit_bytes"] = part_limit
    for key in ("python", "vcredist", "cellpose"):
        artifact = manifest[key]
        path = tmp_path / key
        path.write_bytes(key.encode() * (400 if key == "cellpose" else 1))
        artifact.update(file=key, size=path.stat().st_size, sha256=release.sha256(path))
    monkeypatch.setattr(make, "load_manifest", lambda: manifest)
    docs = tmp_path / "docs"
    docs.mkdir(exist_ok=True)
    (docs / "index.html").write_text("<html>ok</html>", encoding="utf-8")
    return manifest, docs


@pytest.mark.parametrize(("variant", "profile"), [("update-cpu", "cpu"), ("update-cuda", "cuda")])
def test_update_same_lock_embeds_only_delta_and_reuses_model(release, tmp_path, monkeypatch, variant, profile):
    make = release.make_payload
    manifest, docs = _setup_fake_manifest(release, tmp_path, monkeypatch)
    app = _make_wheel(tmp_path, "spinalatlas", "0.0.4", 20)
    dep = _make_wheel(tmp_path, "torch", f"2.0+{profile}", 30)
    lock_file = tmp_path / f"{profile}.lock"
    lock_file.write_text(f"torch==2.0+{profile} --hash=sha256:{release.sha256(dep)}\n", encoding="utf-8")

    monkeypatch.setattr(make.locks, "lock_path", lambda p: lock_file)
    monkeypatch.setattr(make.locks, "verify", lambda p: [dep])
    monkeypatch.setattr(make.locks, "urls", lambda p: {dep.name: "https://example.invalid/torch.whl"})

    base = {
        "version": "0.0.3",
        "python_version": manifest["product"]["python_version"],
        "locks": {profile: release.sha256(lock_file)},
        "dependencies": {profile: {f"torch==2.0+{profile}": release.sha256(dep)}},
        "external": make.artifacts(manifest),
    }
    tools = [BUILD / "runtime_validation.py", BUILD / "relocate_runtime.py", lock_file]
    made = make.build("0.0.4", app, docs, tools, tmp_path / "work", [variant], bases=[base])

    info = made[variant]
    assert info["exe_name"] == f"SpinalAtlasUpdate-0.0.4-from-0.0.3-x64-{profile}.exe"
    assert info["parts"] == []
    data = json.loads(info["manifest"].read_bytes())
    assert data["distribution_type"] == variant
    assert set(data["profiles"]) == {profile}
    assert data["profiles"][profile]["wheel_count"] == 0
    assert data["profiles"][profile]["download_bytes"] == 0
    assert {r["file"] for r in data["artifacts"]} == {app.name, "docs.zip", "runtime-validation.zip"}
    assert all(not r["sources"] and not r["full_parts"] and r.get("embedded_entry") for r in data["artifacts"])
    assert data["update_base"]["from_versions"] == ["0.0.3"]
    assert data["update_base"]["profiles"][profile]["changed_wheels"] == []
    assert data["update_base"]["profiles"][profile]["removed_packages"] == []
    reused = {r["file"]: r["sha256"] for r in data["update_base"]["reused_artifacts"]}
    assert reused == {"cellpose": manifest["cellpose"]["sha256"], "vcredist": manifest["vcredist"]["sha256"]}

    portable = release.offline_files(info["bundle"], data)
    assert portable == [info["bundle"].name]
    with zipfile.ZipFile(info["bundle"]) as outer:
        tools_row = next(r for r in data["artifacts"] if r["kind"] == "runtime-tools")
        with zipfile.ZipFile(io.BytesIO(outer.read(tools_row["embedded_entry"]))) as rt:
            assert set(rt.namelist()) == {"runtime_validation.py", "relocate_runtime.py", f"{profile}.lock"}


def test_update_partial_lock_delta_and_large_wheel_split(release, tmp_path, monkeypatch):
    make = release.make_payload
    manifest, docs = _setup_fake_manifest(release, tmp_path, monkeypatch, part_limit=1300, embed_limit=2000)
    app = _make_wheel(tmp_path, "spinalatlas", "0.0.4", 20)
    unchanged = _make_wheel(tmp_path, "pkg-same", "1.0", 20)
    changed_big = _make_wheel(tmp_path, "pkg-big", "2.0", 4000)
    added = _make_wheel(tmp_path, "pkg-new", "1.0", 20)
    lock_file = tmp_path / "cuda.lock"
    lock_file.write_text(
        "\n".join([
            f"pkg-same==1.0 --hash=sha256:{release.sha256(unchanged)}",
            f"pkg-big==2.0 --hash=sha256:{release.sha256(changed_big)}",
            f"pkg-new==1.0 --hash=sha256:{release.sha256(added)}",
        ]) + "\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(make.locks, "lock_path", lambda p: lock_file)
    monkeypatch.setattr(make.locks, "verify", lambda p: [unchanged, changed_big, added])
    monkeypatch.setattr(make.locks, "urls", lambda p: {w.name: f"https://example.invalid/{w.name}" for w in (unchanged, changed_big, added)})

    base = {
        "version": "0.0.3",
        "python_version": manifest["product"]["python_version"],
        "locks": {"cuda": "0" * 64},
        "dependencies": {
            "cuda": {
                "pkg-same==1.0": release.sha256(unchanged),
                "pkg-big==1.0": "1" * 64,
                "pkg-removed==0.9": "2" * 64,
            }
        },
        "external": make.artifacts(manifest),
    }
    tools = [BUILD / "runtime_validation.py", BUILD / "relocate_runtime.py", lock_file]
    made = make.build("0.0.4", app, docs, tools, tmp_path / "work", ["update-cuda"], bases=[base])

    info = made["update-cuda"]
    data = json.loads(info["manifest"].read_bytes())
    assert data["profiles"]["cuda"]["wheel_count"] == 2
    wheel_files = {r["file"] for r in data["artifacts"] if r["kind"] == "wheel"}
    assert wheel_files == {app.name, changed_big.name, added.name}
    assert unchanged.name not in wheel_files
    assert data["update_base"]["profiles"]["cuda"]["changed_wheels"] == sorted([changed_big.name, added.name])
    assert data["update_base"]["profiles"]["cuda"]["removed_packages"] == ["pkg-removed"]
    # Большое изменённое колесо разрезано на .bin части, а неизменённый cellpose — нет.
    assert len(info["parts"]) >= 2
    assert all("pkg-big" in p.name for p in info["parts"])
    assert not any("cellpose" in p.name for p in info["parts"])
    portable = release.offline_files(info["bundle"], data)
    assert set(portable) == {info["bundle"].name, *(p.name for p in info["parts"])}
    big_row = next(r for r in data["artifacts"] if r["file"] == changed_big.name)
    reassembled = b"".join((tmp_path / "work/parts" / p["file"]).read_bytes() for p in big_row["full_parts"])
    assert hashlib.sha256(reassembled).hexdigest() == release.sha256(changed_big)


def test_update_changed_model_is_included_and_split(release, tmp_path, monkeypatch):
    make = release.make_payload
    manifest, docs = _setup_fake_manifest(release, tmp_path, monkeypatch, part_limit=1300, embed_limit=2000)
    app = _make_wheel(tmp_path, "spinalatlas", "0.0.4", 20)
    dep = _make_wheel(tmp_path, "torch", "2.0+cpu", 20)
    lock_file = tmp_path / "cpu.lock"
    lock_file.write_text(f"torch==2.0+cpu --hash=sha256:{release.sha256(dep)}\n", encoding="utf-8")
    monkeypatch.setattr(make.locks, "lock_path", lambda p: lock_file)
    monkeypatch.setattr(make.locks, "verify", lambda p: [dep])
    monkeypatch.setattr(make.locks, "urls", lambda p: {dep.name: "https://example.invalid/torch.whl"})

    old_external = [dict(e) for e in make.artifacts(manifest)]
    for e in old_external:
        if e["kind"] == "model":
            e["sha256"] = "9" * 64
    base = {
        "version": "0.0.3",
        "python_version": manifest["product"]["python_version"],
        "locks": {"cpu": release.sha256(lock_file)},
        "dependencies": {"cpu": {"torch==2.0+cpu": release.sha256(dep)}},
        "external": old_external,
    }
    tools = [BUILD / "runtime_validation.py", BUILD / "relocate_runtime.py", lock_file]
    made = make.build("0.0.4", app, docs, tools, tmp_path / "work", ["update-cpu"], bases=[base])
    data = json.loads(made["update-cpu"]["manifest"].read_bytes())
    assert any(r["kind"] == "model" and r["full_parts"] for r in data["artifacts"])
    assert not any(r["kind"] == "model" for r in data["update_base"]["reused_artifacts"])
    assert len(made["update-cpu"]["parts"]) == 3


def test_update_guards_missing_base_and_python_mismatch(release, tmp_path, monkeypatch):
    make = release.make_payload
    manifest, docs = _setup_fake_manifest(release, tmp_path, monkeypatch)
    app = _make_wheel(tmp_path, "spinalatlas", "0.0.4", 20)
    with pytest.raises(ValueError, match="--from"):
        make.build("0.0.4", app, docs, [], tmp_path / "w1", ["update-cpu"])
    bad_base = {
        "version": "0.0.3",
        "python_version": "3.12.9",
        "locks": {"cpu": "0" * 64},
        "dependencies": {"cpu": {}},
        "external": make.artifacts(manifest),
    }
    with pytest.raises(ValueError, match="Python"):
        make.build("0.0.4", app, docs, [], tmp_path / "w2", ["update-cpu"], bases=[bad_base])


def test_load_base_from_git_tag_002(release):
    base = release.make_payload.load_base("0.0.2")
    assert base["version"] == "0.0.2"
    assert base["python_version"] == "3.13.18"
    assert set(base["locks"]) == {"client", "cpu", "cuda"}
    assert "torch" in {k.split("==")[0] for k in base["dependencies"]["cpu"]}
    assert any(e["kind"] == "model" and e["file"] == "cpsam_v2" for e in base["external"])
