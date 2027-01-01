"""Безопасная релокация Scripts/*.exe и venv после клонирования Python runtime в новый каталог r/<new_id>."""
from __future__ import annotations

import argparse
import io
import os
import re
import zipfile
from pathlib import Path

ZIP_MAGIC = b"PK\x03\x04"


def _norm(p: str) -> str:
    return os.path.normcase(os.path.normpath(p))


def _format_shebang(exe_path: str, trailing_args: str, newline: bytes) -> bytes:
    quoted = f'"{exe_path}"' if (" " in exe_path or "\t" in exe_path) else exe_path
    suffix = f" {trailing_args}" if trailing_args else ""
    return f"#!{quoted}{suffix}".encode("utf-8") + newline


def _parse_shebang(raw: bytes) -> tuple[str, str, bytes] | None:
    if not raw.startswith(b"#!"):
        return None
    newline = b"\r\n" if raw.endswith(b"\r\n") else b"\n"
    line = raw[2:].rstrip(b"\r\n").decode("utf-8", errors="strict").strip()
    if not line:
        return None
    if line.startswith('"'):
        end = line.find('"', 1)
        if end < 0:
            return None
        return line[1:end], line[end + 1:].strip(), newline
    parts = line.split(None, 1)
    return parts[0], (parts[1].strip() if len(parts) > 1 else ""), newline


def relocate_exe(path: Path, old_runtime: str, new_python: str, new_pythonw: str | None = None) -> bool:
    """Обновляет встроенный shebang в pip/distlib Windows launcher .exe, проверяя целостность ZIP-хвоста."""
    data = path.read_bytes()
    zpos = data.find(ZIP_MAGIC)
    if zpos <= 0:
        return False
    spos = data.rfind(b"#!", 0, zpos)
    if spos < 0 or zpos - spos > 4096:
        return False
    parsed = _parse_shebang(data[spos:zpos])
    if parsed is None:
        return False
    target_exe, extra_args, newline = parsed
    old_prefix = _norm(old_runtime).rstrip("\\/") + os.sep
    if not _norm(target_exe).startswith(old_prefix):
        return False
    is_gui = Path(target_exe).name.lower() == "pythonw.exe"
    replacement = (new_pythonw or new_python) if is_gui else new_python
    new_shebang = _format_shebang(replacement, extra_args, newline)
    updated = data[:spos] + new_shebang + data[zpos:]
    with zipfile.ZipFile(io.BytesIO(updated)) as zf:
        if zf.testzip() is not None:
            raise RuntimeError(f"повреждён ZIP-хвост после релокации {path.name}")
    tmp = path.with_name(path.name + ".reloc")
    tmp.write_bytes(updated)
    os.replace(tmp, path)
    return True


def relocate_text_file(path: Path, old_runtime: str, new_runtime: str) -> bool:
    """Обновляет текстовые скрипты активации и .pth, ссылающиеся на прежний каталог runtime."""
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return False
    old_win = str(Path(old_runtime))
    new_win = str(Path(new_runtime))
    old_posix = Path(old_runtime).as_posix()
    new_posix = Path(new_runtime).as_posix()
    updated = re.sub(re.escape(old_win), lambda _: new_win, text, flags=re.IGNORECASE)
    updated = re.sub(re.escape(old_posix), lambda _: new_posix, updated, flags=re.IGNORECASE)
    if updated == text:
        return False
    tmp = path.with_name(path.name + ".reloc")
    tmp.write_text(updated, encoding="utf-8")
    os.replace(tmp, path)
    return True


def _site_packages(scripts_dir: Path, venv_dir: Path | None) -> Path | None:
    root = venv_dir if venv_dir is not None else scripts_dir.parent
    sp = root / "Lib" / "site-packages"
    return sp if sp.is_dir() else None


def find_stale_references(scripts_dir: Path, old_runtime: str, venv_dir: Path | None = None) -> list[str]:
    """Проверяет, что после релокации не осталось .exe, скриптов или .pth, указывающих на старый runtime."""
    stale: list[str] = []
    old_prefix = _norm(old_runtime).rstrip("\\/") + os.sep
    old_win = str(Path(old_runtime)).lower()
    old_posix = Path(old_runtime).as_posix().lower()
    if scripts_dir.is_dir():
        for exe in sorted(scripts_dir.glob("*.exe")):
            data = exe.read_bytes()
            zpos = data.find(ZIP_MAGIC)
            if zpos <= 0:
                continue
            spos = data.rfind(b"#!", 0, zpos)
            if spos < 0 or zpos - spos > 4096:
                continue
            parsed = _parse_shebang(data[spos:zpos])
            if parsed and _norm(parsed[0]).startswith(old_prefix):
                stale.append(exe.name)
        for script in sorted(scripts_dir.glob("*-script.py*")):
            txt = script.read_text(encoding="utf-8", errors="ignore").lower()
            if old_win in txt or old_posix in txt:
                stale.append(script.name)
    sp = _site_packages(scripts_dir, venv_dir)
    if sp is not None:
        for pth in sorted(sp.glob("*.pth")):
            txt = pth.read_text(encoding="utf-8", errors="ignore").lower()
            if old_win in txt or old_posix in txt:
                stale.append(f"site-packages/{pth.name}")
    if venv_dir is not None:
        cfg = venv_dir / "pyvenv.cfg"
        if cfg.is_file():
            txt = cfg.read_text(encoding="utf-8", errors="ignore").lower()
            if old_win in txt or old_posix in txt:
                stale.append("pyvenv.cfg")
    return stale


def relocate_runtime(old_runtime: Path, new_runtime: Path, new_python: Path, *, venv_dir: Path | None = None) -> dict[str, int]:
    """Выполняет полную релокацию Scripts/*.exe, скриптов, .pth и pyvenv.cfg внутри нового runtime."""
    scripts_dir = new_python.parent / "Scripts"
    if not scripts_dir.is_dir() and new_python.parent.name.lower() == "scripts":
        scripts_dir = new_python.parent
    new_pythonw = new_python.with_name("pythonw.exe")
    exes = 0
    texts = 0
    if scripts_dir.is_dir():
        for exe in sorted(scripts_dir.glob("*.exe")):
            if relocate_exe(exe, str(old_runtime), str(new_python), str(new_pythonw) if new_pythonw.is_file() else None):
                exes += 1
        for name in ("activate", "activate.bat", "Activate.ps1", "deactivate.bat"):
            p = scripts_dir / name
            if p.is_file() and relocate_text_file(p, str(old_runtime), str(new_runtime)):
                texts += 1
        for script in sorted(scripts_dir.glob("*-script.py*")):
            if relocate_text_file(script, str(old_runtime), str(new_runtime)):
                texts += 1
    sp = _site_packages(scripts_dir, venv_dir)
    if sp is not None:
        for pth in sorted(sp.glob("*.pth")):
            if relocate_text_file(pth, str(old_runtime), str(new_runtime)):
                texts += 1
    if venv_dir is not None:
        cfg = venv_dir / "pyvenv.cfg"
        if cfg.is_file() and relocate_text_file(cfg, str(old_runtime), str(new_runtime)):
            texts += 1
    stale = find_stale_references(scripts_dir, str(old_runtime), venv_dir)
    if stale:
        raise RuntimeError("остались ссылки на прежний runtime: " + ", ".join(stale))
    return {"exes": exes, "texts": texts}


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--old-runtime", type=Path, required=True)
    p.add_argument("--new-runtime", type=Path, required=True)
    p.add_argument("--new-python", type=Path, required=True)
    p.add_argument("--venv-dir", type=Path)
    a = p.parse_args()
    res = relocate_runtime(a.old_runtime, a.new_runtime, a.new_python, venv_dir=a.venv_dir)
    print(f"релокация завершена: exe={res['exes']}, text={res['texts']}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
