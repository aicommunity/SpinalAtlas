"""Замороженные входы: что именно вошло в расчёт. Лежат рядом с результатом, по ним расчёт можно повторить."""
from __future__ import annotations

import json
import shutil

from pydantic import BaseModel

from .. import __version__
from .._build import build
from ..core import io, regions
from ..core.paths import use_workspace
from .base import Context, Task

FILE, FOLDER = "inputs.json", "inputs"
IMAGE = "image"  # снимок велик и сам не меняется: от него хранится только контрольная сумма
ATLAS = "atlas"


def paths(params: BaseModel) -> dict[str, str]:
    """Параметры, которые называют файлы рабочего пространства."""
    found = {}
    for name, f in type(params).model_fields.items():
        extra = f.json_schema_extra if isinstance(f.json_schema_extra, dict) else {}
        if extra.get("format") == "workspace-path" and getattr(params, name):
            found[name] = getattr(params, name)
    return found


def record(task: Task, params: BaseModel, ctx: Context) -> None:
    files = {}
    (ctx.out / FOLDER).mkdir(parents=True, exist_ok=True)
    for name, rel in paths(params).items():
        src = ctx.path(rel)
        if not src.is_file():
            raise FileNotFoundError(f"нет входного файла: {rel}")
        files[name] = {"path": rel, "sha256": io.sha256(src)}
        if name == IMAGE and (snapshot := getattr(params, "specimen", None)):
            if snapshot.get("sha256") != files[name]["sha256"]:
                raise ValueError("снимок изменён после постановки в очередь: запустите расчёт заново")
        if name != IMAGE:
            files[name]["copy"] = f"{FOLDER}/{name}{src.suffix}"
            shutil.copyfile(src, ctx.out / files[name]["copy"])
    if ATLAS in type(params).model_fields and ATLAS not in files:  # правки атласа, какие есть сейчас
        copy = ctx.out / FOLDER / f"{ATLAS}.json"
        with use_workspace(ctx.workspace):
            copy.write_text(json.dumps(regions.current_edits(), ensure_ascii=False, sort_keys=True), encoding="utf-8")
        files[ATLAS] = {"path": None, "sha256": io.sha256(copy), "copy": f"{FOLDER}/{ATLAS}.json"}
    io.write_json(ctx.out / FILE, {"schema": 2, "type": task.name, "params": params.model_dump(mode="json"), "files": files,
                                   "program": {"version": __version__, "build": build()}})
