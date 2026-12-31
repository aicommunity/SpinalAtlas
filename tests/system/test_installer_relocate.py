"""Тесты безопасной релокации Scripts/*.exe и venv (installer/build/relocate_runtime.py)."""
from __future__ import annotations

import importlib
import io
import sys
import zipfile
from pathlib import Path

import pytest

BUILD = Path(__file__).resolve().parents[2] / "installer/build"


@pytest.fixture
def reloc(monkeypatch):
    monkeypatch.syspath_prepend(str(BUILD))
    return importlib.import_module("relocate_runtime")


def _make_fake_launcher(target_python: str) -> bytes:
    """Создаёт реалистичный distlib-подобный .exe: PE-префикс + shebang + ZIP-хвост с __main__.py."""
    pe_stub = b"MZ" + b"\x00" * 128 + b"#!\x00fake-string-table-entry\x00" + b"\x00" * 64
    quoted = f'"{target_python}"' if " " in target_python else target_python
    shebang = f"#!{quoted}\r\n".encode("utf-8")
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("__main__.py", "print('ok')\n")
    return pe_stub + shebang + buf.getvalue()


def test_relocate_exe_updates_shebang_and_preserves_zip(reloc, tmp_path):
    old_rt = tmp_path / "Program Files" / "SpinalAtlas" / "r" / "20261229T120000-11111111"
    new_rt = tmp_path / "Program Files" / "SpinalAtlas" / "r" / "20261231T150000-22222222"
    scripts = new_rt / "python" / "Scripts"
    scripts.mkdir(parents=True)
    new_py = new_rt / "python" / "python.exe"
    new_py.write_bytes(b"")

    cli_exe = scripts / "uvicorn.exe"
    cli_exe.write_bytes(_make_fake_launcher(str(old_rt / "python" / "python.exe")))
    other_exe = scripts / "unrelated.exe"
    other_exe.write_bytes(_make_fake_launcher(r"C:\Other\python.exe"))

    assert reloc.find_stale_references(scripts, str(old_rt)) == ["uvicorn.exe"]
    res = reloc.relocate_runtime(old_rt, new_rt, new_py)
    assert res["exes"] == 1
    assert reloc.find_stale_references(scripts, str(old_rt)) == []

    data = cli_exe.read_bytes()
    zpos = data.find(b"PK\x03\x04")
    spos = data.rfind(b"#!", 0, zpos)
    assert str(new_py).encode("utf-8") in data[spos:zpos]
    with zipfile.ZipFile(io.BytesIO(data)) as zf:
        assert zf.testzip() is None
        assert zf.read("__main__.py") == b"print('ok')\n"

    # Несвязанный .exe не тронут
    assert b"C:\\Other\\python.exe" in other_exe.read_bytes()


def test_relocate_venv_activate_and_pyvenv_cfg(reloc, tmp_path):
    old_rt = tmp_path / "r" / "old-id"
    new_rt = tmp_path / "r" / "new-id"
    venv = new_rt / "env"
    scripts = venv / "Scripts"
    scripts.mkdir(parents=True)
    new_py = scripts / "python.exe"
    new_py.write_bytes(b"")
    (venv / "pyvenv.cfg").write_text(f"home = C:\\Python313\nprompt = {old_rt}\\env\n", encoding="utf-8")
    (scripts / "activate.bat").write_text(f'set "VIRTUAL_ENV={old_rt}\\env"\n', encoding="utf-8")
    (scripts / "tool.exe").write_bytes(_make_fake_launcher(str(old_rt / "env" / "Scripts" / "python.exe")))

    assert sorted(reloc.find_stale_references(scripts, str(old_rt), venv)) == ["pyvenv.cfg", "tool.exe"]
    res = reloc.relocate_runtime(old_rt, new_rt, new_py, venv_dir=venv)
    assert res == {"exes": 1, "texts": 2}
    assert reloc.find_stale_references(scripts, str(old_rt), venv) == []
    assert str(new_rt) in (venv / "pyvenv.cfg").read_text(encoding="utf-8")
    assert str(new_rt) in (scripts / "activate.bat").read_text(encoding="utf-8")


def test_relocate_real_venv_launcher_copy(reloc, tmp_path):
    """Проверка на реальном бинарнике pip-обёртки из текущей .venv (если доступен)."""
    real_exe = Path(sys.executable).parent / "pytest.exe"
    if not real_exe.is_file():
        pytest.skip("нет pytest.exe в текущем окружении")
    copy_dir = tmp_path / "new_rt" / "python" / "Scripts"
    copy_dir.mkdir(parents=True)
    copied = copy_dir / "pytest.exe"
    copied.write_bytes(real_exe.read_bytes())
    old_root = Path(sys.executable).resolve().parents[1]
    new_py = tmp_path / "new_rt" / "python" / "python.exe"
    new_py.write_bytes(b"")

    changed = reloc.relocate_exe(copied, str(old_root), str(new_py))
    assert changed is True
    with zipfile.ZipFile(io.BytesIO(copied.read_bytes())) as zf:
        assert zf.testzip() is None
