"""Контроль ложного успеха сборки на крошечных вымышленных файлах."""
import hashlib
import importlib
import json
import os
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

pytestmark = pytest.mark.skipif(sys.version_info < (3, 11), reason="скрипты сборки используют tomllib из Python 3.11+")
BUILD = Path(__file__).resolve().parents[2] / "installer/build"


@pytest.fixture
def release(monkeypatch):
    monkeypatch.syspath_prepend(str(BUILD))
    return importlib.import_module("candidate")


def test_frozen_restore_does_not_change_lock(release, tmp_path, monkeypatch):
    locks = release.locks
    lock = tmp_path / "cpu.lock"
    wheel = "test-1-py3-none-any.whl"
    sample = tmp_path / wheel
    sample.write_bytes(b"test")
    lock.write_text("test==1 --hash=sha256:" + release.sha256(sample) + "\n", encoding="utf-8")
    before = lock.read_bytes()
    monkeypatch.setattr(locks, "LOCKS", tmp_path)
    command = locks.download_command("cpu", tmp_path / "new", refresh=False)
    assert str(lock) in command and "--require-hashes" in command and "--no-deps" in command
    assert all(not x.endswith(".in") for x in command)
    assert "--require-hashes" not in locks.download_command("cpu", tmp_path / "new", refresh=True)
    monkeypatch.setattr(locks, "CACHE", tmp_path)
    monkeypatch.setattr(locks, "WHEELHOUSE", tmp_path / "cache")
    monkeypatch.setattr(locks, "sys", SimpleNamespace(platform="win32", version_info=(3, 13), executable="python"))
    monkeypatch.setattr(locks, "official_url", lambda file, index: "https://example.invalid/" + file.name)

    def run(args, **kw):
        (Path(args[args.index("--dest") + 1]) / wheel).write_bytes(sample.read_bytes())
        return SimpleNamespace(returncode=0)

    monkeypatch.setattr(locks.subprocess, "run", run)
    installed, = locks.download("cpu", refresh=False)
    assert lock.read_bytes() == before and installed.read_bytes() == b"test"
    sample.write_bytes(b"wrong")
    with pytest.raises(RuntimeError, match="cpu.lock"):
        locks.download("cpu", refresh=False)
    assert lock.read_bytes() == before and installed.read_bytes() == b"test"


def test_dirty_tree_blocks_candidate(release, monkeypatch):
    def run(args, **kw):
        return SimpleNamespace(stdout=" M README.md\n" if "status" in args else "1" * 40 + "\n")

    monkeypatch.setattr(release.subprocess, "run", run)
    with pytest.raises(RuntimeError, match="коммит"):
        release.clean_commit()


def test_fresh_output_and_complete_hashes(release, tmp_path):
    old = tmp_path / "0.0.1"
    old.mkdir()
    sentinel = old / "SpinalAtlasSetup-old.exe"
    sentinel.write_bytes(b"working")
    with pytest.raises(RuntimeError):
        with release.output(tmp_path, "0.0.1", "1" * 40) as new:
            assert new != old
            raise RuntimeError("interrupted")
    assert list(tmp_path.iterdir()) == [old] and sentinel.read_bytes() == b"working"
    with release.output(tmp_path, "0.0.1", "1" * 40) as new:
        for name in ("app.exe", "data.bin", "test.whl", "test.tar.gz"):
            (new / name).write_bytes(name.encode())
        release.write_report(new, {"version": "0.0.1", "commit": "1" * 40})
    folder, = [p for p in tmp_path.iterdir() if p != old]
    verified = release.verify_files(folder)
    assert len(verified["files"]) == 4 and len((folder / "SHA256SUMS.txt").read_text().splitlines()) == 5
    (folder / "test.whl").write_bytes(b"changed")
    with pytest.raises(ValueError):
        release.verify_files(folder)
    assert sentinel.read_bytes() == b"working"


def test_missing_notice_fails(release, tmp_path):
    (tmp_path / "THIRD_PARTY_NOTICES.md").write_text("SpinalAtlas", encoding="utf-8")
    with pytest.raises(ValueError):
        release.check_notices(tmp_path, [])


@pytest.mark.skipif(sys.platform != "win32", reason="Windows PowerShell")
def test_vm_file_verification_is_not_a_pass_for_installer(release, tmp_path):
    folder = tmp_path / "комплект"
    folder.mkdir()
    item = folder / "test.bin"
    item.write_bytes(b"ok")
    release.write_report(folder, {"version": "0.0.1", "commit": "a" * 40, "variants": ["client", "lite", "full", "full-cpu"]})
    digest = hashlib.sha256((folder / "build-report.json").read_bytes()).hexdigest()
    for problem in ("none", "commit", "digest", "file"):
        changed = problem != "none"
        if problem == "file":
            item.write_bytes(b"no")
        evidence = tmp_path / f"result-{problem}"
        # Windows PowerShell 5.1 должен работать и при запуске из pwsh 7.
        env = dict(os.environ)
        proc = subprocess.run(["powershell.exe", "-NoProfile", "-File", BUILD.parent / "tests/vm_check.ps1",
                               "-Bundle", folder, "-Evidence", evidence, "-Case", "Verify",
                               "-ExpectedCommit", ("b" if problem == "commit" else "a") * 40,
                               "-ExpectedReportSha256", "0" * 64 if problem == "digest" else digest], env=env, capture_output=True)
        path, = evidence.glob("*/case.json")
        case = json.loads(path.read_text(encoding="utf-8-sig"))
        assert bool(proc.returncode) == changed
        assert case["status"] == ("failed" if changed else "files-only")
        assert case["steps"] == []
