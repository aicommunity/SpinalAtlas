"""Какая это сборка. До первого выпуска номер версии один и тот же, поэтому сборки различаются датой и коммитом.

В пакете лежит build.json, его пишет setup.py. При работе из исходников сведения берутся из git.
"""
from __future__ import annotations

import json
import subprocess
from functools import lru_cache
from pathlib import Path

HERE = Path(__file__).resolve().parent


def from_git(root: Path) -> dict | None:
    if not (root / ".git").exists():
        return None
    try:
        def git(*a: str) -> str:
            # stdin закрыт: вход сервера читает отдельный поток, и на Windows программа с таким же входом зависла бы
            return subprocess.run(["git", "-C", str(root), "-c", f"safe.directory={root.as_posix()}", *a], stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=15, check=True).stdout.strip()
        commit, date = git("log", "-1", "--format=%H %cd", "--date=format:%Y-%m-%d").split()
        return {"commit": commit[:7], "full_commit": commit, "date": date, "changed": bool(git("status", "--porcelain", "--untracked-files=no", "--", "spinalatlas"))}
    except (OSError, ValueError, subprocess.SubprocessError):
        return None


@lru_cache
def info() -> dict:
    p = HERE / "build.json"
    if p.is_file():
        return json.loads(p.read_text(encoding="utf-8"))
    return from_git(HERE.parent) or {"commit": "", "date": "", "changed": False}


@lru_cache
def build() -> str:
    """«25.12.2026 a1b2c3d»; звёздочка — в исходниках есть незаписанные правки."""
    b = info()
    if not b["commit"]:
        return ""
    y, m, d = b["date"].split("-")
    return f"{d}.{m}.{y} {b['commit']}{'*' if b['changed'] else ''}"
