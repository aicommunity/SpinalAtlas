"""Общие пути и чтение payload.toml для сборки установщиков."""
from __future__ import annotations

import hashlib
import os
import sys
from pathlib import Path, PurePosixPath, PureWindowsPath

import tomllib

ROOT = Path(__file__).resolve().parents[2]
INSTALLER = ROOT / "installer"
CACHE = Path(os.environ.get("SPINALATLAS_BUILD_CACHE") or INSTALLER / ".cache").resolve()
DIST = INSTALLER / "dist"  # готовые установщики, не в git
ARTIFACT_CACHE = CACHE / "artifacts"


def load_manifest() -> dict:
    with open(INSTALLER / "payload.toml", "rb") as f:
        return tomllib.load(f)


def artifacts(manifest: dict) -> list[dict]:
    """Закреплённые внешние файлы, кроме колёс."""
    return [{**manifest[key], "kind": kind, "id": key} for key, kind in (("python", "python"), ("vcredist", "prerequisite"), ("cellpose", "model"))]


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while chunk := f.read(1 << 20):
            h.update(chunk)
    return h.hexdigest()


def safe_relative(value: str) -> Path:
    """Относительный путь из манифеста или архива; абсолютные и с обходом каталога отвергаются."""
    if not isinstance(value, str) or not value.strip():
        raise ValueError("нужен непустой относительный путь")
    posix, windows = PurePosixPath(value.replace("\\", "/")), PureWindowsPath(value)
    if posix.is_absolute() or windows.is_absolute() or windows.drive or any(p in {"", ".", ".."} for p in posix.parts):
        raise ValueError(f"недопустимый путь: {value!r}")
    return Path(*posix.parts)


def say(*args) -> None:
    print(*args, flush=True)


def fail(message: str) -> None:
    print(f"ОШИБКА: {message}", file=sys.stderr, flush=True)
    raise SystemExit(1)
