"""Где лежат данные: встроенные ресурсы пакета и рабочее пространство пользователя.

Относительный путь считается от рабочего пространства, путь с приставкой «pkg:» — от ресурсов пакета.
"""
from __future__ import annotations

import json
import os
import sys
import uuid
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path

RESOURCES = Path(__file__).resolve().parents[1] / "resources"
ENV = "SPINALATLAS_HOME"
MARKER = "spinalatlas.json"
FOLDERS = ("images", "annotations", "atlas_edits", "configs", "runs", "models", "state")
_current: ContextVar[Path | None] = ContextVar("workspace", default=None)


def default_workspace() -> Path:
    if sys.platform == "win32":
        return Path.home() / "Documents" / "SpinalAtlas" / "Workspace"
    return Path.home() / "spinalatlas"


def learn_root() -> Path:
    """Папка ученика на его собственной машине: успехи и программы."""
    if os.environ.get("SPINALATLAS_LEARN"):
        return Path(os.environ["SPINALATLAS_LEARN"]).expanduser().resolve()
    return default_workspace().parent / "Learn" if sys.platform == "win32" else Path.home() / "spinalatlas-learn"


def workspace() -> Path:
    """Явно выбранное пространство, затем SPINALATLAS_HOME, затем папка с меткой выше текущей, затем папка по умолчанию."""
    if (p := _current.get()) is not None:
        return p
    if os.environ.get(ENV):
        return Path(os.environ[ENV]).expanduser().resolve()
    here = Path.cwd()
    for p in (here, *here.parents):
        if (p / MARKER).is_file():
            return p
    return default_workspace()


@contextmanager
def use_workspace(path: str | Path):
    token = _current.set(Path(path).expanduser().resolve())
    try:
        yield _current.get()
    finally:
        _current.reset(token)


def init_workspace(path: str | Path | None = None) -> Path:
    """Создаёт папки и метку. Существующие файлы не трогает."""
    root = Path(path).expanduser().resolve() if path else workspace()
    for f in FOLDERS:
        (root / f).mkdir(parents=True, exist_ok=True)
    marker = root / MARKER
    if not marker.exists():
        marker.write_text(json.dumps({"schema": 1, "id": uuid.uuid4().hex}, indent=1), encoding="utf-8")
    return root


def workspace_id(root: Path) -> str | None:
    try:
        return json.loads((root / MARKER).read_text(encoding="utf-8")).get("id")
    except (OSError, ValueError):
        return None


def resolve(path: str | Path) -> Path:
    s = str(path)
    if s.startswith("pkg:"):
        return RESOURCES / s[4:]
    p = Path(path)
    return p if p.is_absolute() else workspace() / p


def config_path(name: str) -> Path:
    """Настройка из рабочего пространства, а если её там нет — встроенная."""
    if name.endswith((".yaml", ".yml")):
        return resolve(name)
    own = workspace() / "configs" / f"{name}.yaml"
    return own if own.is_file() else RESOURCES / "configs" / f"{name}.yaml"
