"""Автозапуск двух копий. Ни одна проверка не обращается к планировщику."""
import json
import os
import subprocess
import sys
import xml.etree.ElementTree as ET
from dataclasses import asdict
from pathlib import Path

import pytest

from spinalatlas.service import manager


@pytest.fixture
def registered(monkeypatch, tmp_path):
    monkeypatch.setenv("SPINALATLAS_CONFIG", str(tmp_path))
    monkeypatch.setenv("SPINALATLAS_LAUNCHER", str(tmp_path / "Программа" / "launcher.exe"))
    monkeypatch.setenv("SPINALATLAS_INSTALL_ID", "a" * 32)
    monkeypatch.setenv("SPINALATLAS_INSTALL_SCOPE", "user")
    monkeypatch.setattr(sys, "platform", "win32")
    calls = []
    monkeypatch.setattr(manager, "_run", lambda *args, **kw: calls.append(args))
    monkeypatch.setattr(manager, "restart", lambda s: None)
    service = manager.Service("named", "worker", str(tmp_path), ["worker"], "system")
    manager.install(service)
    calls.clear()
    return service, calls


def test_windows_owner_record_and_task(registered, tmp_path):
    service, _ = registered
    data = json.loads((tmp_path / "services" / "named.json").read_text(encoding="utf-8"))
    assert data["install_id"] == "a" * 32 and data["install_scope"] == "user"
    assert data["launcher"] == str(tmp_path / "Программа" / "launcher.exe")
    task = ET.fromstring(manager.task_xml(service))
    assert task.findtext(".//{*}Description") == "SpinalAtlas:user:" + "a" * 32
    assert task.find(".//{*}BootTrigger") is not None
    assert task.findtext(".//{*}Command") == data["launcher"]


@pytest.mark.parametrize(("key", "value"), [
    ("SPINALATLAS_INSTALL_ID", "b" * 32),
    ("SPINALATLAS_INSTALL_SCOPE", "machine"),
    ("SPINALATLAS_LAUNCHER", r"C:\Temporary\launcher.exe"),
])
def test_other_copy_cannot_replace_task_or_token(registered, monkeypatch, tmp_path, key, value):
    service, calls = registered
    token = manager.worker_env(service.name, "first")
    monkeypatch.setenv(key, value)
    with pytest.raises(manager.ServiceError):
        manager.install(manager.Service(service.name, "worker", str(tmp_path), ["worker"], "system"))
    with pytest.raises(manager.ServiceError):
        manager.worker_env(service.name, "replacement")
    assert not calls and token.read_text() == "SPINALATLAS_WORKER_TOKEN=first\n"


def test_no_blind_uninstall_or_workspace_shutdown():
    shared = Path(__file__).resolve().parents[2] / "installer" / "windows" / "Shared"
    assert "--if-installed" not in (shared / "Uninstaller.cs").read_text(encoding="utf-8")
    assert '"down"' not in (shared / "TrayControl.cs").read_text(encoding="utf-8")


def test_explicit_dir_never_falls_back_to_registered_copy():
    analysis = Path(__file__).resolve().parents[2] / "installer/windows/Setup/Analysis.cs"
    text = analysis.read_text(encoding="utf-8")
    explicit = text.index("if (!string.IsNullOrWhiteSpace(preferredInstallDir))")
    # Не найден /dir: даже команда uninstall не должна перейти к зарегистрированной копии.
    assert text.index("LoadExisting(preferredInstallDir)", explicit) < text.index("RegistryHive.CurrentUser", explicit)


@pytest.mark.skipif(sys.platform != "win32", reason="требуется .NET Framework")
def test_installer_matches_python_task_and_recovers_interrupted_switch(tmp_path, monkeypatch):
    root = Path(__file__).resolve().parents[2] / "installer"
    compiler = Path(os.environ["SystemRoot"]) / "Microsoft.NET/Framework64/v4.0.30319/csc.exe"
    exe = tmp_path / "ownership.exe"
    files = [root / "windows/Shared" / f"{name}.cs" for name in
             ("InstallRecord", "Proc", "UserData", "Uninstaller", "TrayControl", "Autostart")]
    subprocess.run([compiler, "/nologo", "/r:System.Web.Extensions.dll", "/r:Microsoft.CSharp.dll", f"/out:{exe}",
                    *files, root / "windows/Setup/InstallSwitch.cs", root / "tests/OwnershipProbe.cs"], check=True)
    monkeypatch.setenv("SPINALATLAS_CONFIG", str(tmp_path / "isolated"))
    monkeypatch.setenv("SPINALATLAS_LAUNCHER", str(tmp_path / "launcher.exe"))
    for mode in ("user", "machine", "legacy"):
        monkeypatch.setenv("SPINALATLAS_INSTALL_SCOPE", mode if mode != "legacy" else "")
        monkeypatch.setenv("SPINALATLAS_INSTALL_ID", "a" * 32 if mode != "legacy" else "")
        for scope in ("user", "system"):
            ws = str(tmp_path / "Файлы & данные")
            service = manager.Service("named", "system", ws, ["-w", ws, "up"], scope)
            data = asdict(service)
            for key, value in zip(("install_id", "install_scope", "launcher"), manager._owner()):
                if mode == "legacy":
                    del data[key]
                else:
                    data[key] = value
            (tmp_path / "service.json").write_text(json.dumps(data), encoding="utf-8")
            (tmp_path / "task.xml").write_text(manager.task_xml(service), encoding="utf-8")
            subprocess.run([exe, tmp_path, mode], check=True)

    # Kill neither the host service nor Setup. Separate test processes leave
    # the real switching journal on disk on both sides of the commit marker.
    neighbor = tmp_path / "second"
    neighbor.mkdir()
    (neighbor / "launcher.exe").write_bytes(b"other")
    for phase in ("before", "after"):
        folder = tmp_path / phase
        folder.mkdir()
        for name in ("launcher.exe", "install.json"):
            (folder / name).write_bytes(b"previous")
        menu = tmp_path / f"Start Menu {phase}"
        assert subprocess.run([exe, folder, phase, menu], timeout=30).returncode == 23
        journal = folder / ".install-switch"
        path = journal / "journal.json"
        original = json.loads(path.read_bytes())
        assert original["committed"] == (phase == "after")
        # A custom shortcut folder is trusted only when passed again by the caller.
        subprocess.run([exe, folder, "reject"], check=True, timeout=30)
        if phase == "before":
            # Validate the whole journal before restoring even one file.
            for entry in ({"target": str(neighbor / "launcher.exe")}, {"backup": "../launcher.exe"}, None):
                altered = json.loads(json.dumps(original))
                if entry is None:
                    altered["registry"] = {"path": "invalid"}
                else:
                    altered["files"][0].update(entry)
                path.write_text(json.dumps(altered), encoding="utf-8")
                subprocess.run([exe, folder, "reject", menu], check=True, timeout=30)
                assert (folder / "install.json").read_bytes() == b"new"
                assert (folder / "uninstall.exe").exists()
                assert (neighbor / "launcher.exe").read_bytes() == b"other"
            path.write_text(json.dumps(original), encoding="utf-8")
            backup = journal / "0000.bak"
            previous = backup.read_bytes()
            backup.unlink()
            subprocess.run([exe, folder, "reject", menu], check=True, timeout=30)
            assert (folder / "install.json").read_bytes() == b"new"
            backup.write_bytes(previous)
            # Junctions work without enabling developer mode on Windows.
            import _winapi
            alias = tmp_path / "alias"
            _winapi.CreateJunction(str(tmp_path / phase), str(alias))
            try:
                subprocess.run([exe, alias, "reject", menu], check=True, timeout=30)
            finally:
                alias.rmdir()
            assert path.exists()
            scratch = ["launcher.exe.new", "uninstall.exe.previous", "install.json.bak", f"install.json.{'a' * 32}.tmp"]
            for name in scratch:
                (folder / name).write_bytes(b"unfinished")
            (folder / "install.json.personal.tmp").write_bytes(b"keep")
        subprocess.run([exe, folder, "recover", menu], check=True, timeout=30)
        assert not journal.exists()
        for name in ("launcher.exe", "install.json"):
            assert (folder / name).read_bytes() == (b"new" if phase == "after" else b"previous")
        assert (folder / "uninstall.exe").exists() == (phase == "after")
        assert (menu / "SpinalAtlas").exists() == (phase == "after")
        if phase == "before":
            assert not any((folder / name).exists() for name in scratch)
            assert (folder / "install.json.personal.tmp").read_bytes() == b"keep"
        assert (neighbor / "launcher.exe").read_bytes() == b"other"

    for marker in ("journal.json.tmp", "journal.json.done"):
        journal = neighbor / ".install-switch"
        journal.mkdir()
        (journal / marker).write_bytes(b"interrupted")
        if marker.endswith(".done"):
            (journal / "0001.bak").write_bytes(b"old")
        subprocess.run([exe, neighbor, "recover"], check=True, timeout=30)
        assert not journal.exists()
        assert (neighbor / "launcher.exe").read_bytes() == b"other"
