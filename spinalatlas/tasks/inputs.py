"""Замороженные входы: что именно вошло в расчёт. Лежат рядом с результатом, по ним расчёт можно повторить."""
from __future__ import annotations

import hashlib
import json
import shutil
from copy import deepcopy
from functools import lru_cache

from pydantic import BaseModel

from .. import __version__
from .._build import build, info
from ..core import io, regions
from ..core.paths import RESOURCES, use_workspace
from .base import Context, Task

FILE, FOLDER = "inputs.json", "inputs"
IMAGE = "image"  # снимок велик и сам не меняется: от него хранится только контрольная сумма
ATLAS = "atlas"


@lru_cache(maxsize=1)
def _atlas_version() -> str:
    """Отпечаток встроенных геометрий и калибровки для неизменяемой установки."""
    digest = hashlib.sha256()
    for folder in ("atlas", "calibration"):
        for path in sorted((RESOURCES / folder).rglob("*")):
            if path.suffix not in (".geojson", ".json"):
                continue
            digest.update(path.relative_to(RESOURCES).as_posix().encode())
            digest.update(b"\0")
            digest.update(hashlib.sha256(path.read_bytes().replace(b"\r\n", b"\n")).digest())
    return digest.hexdigest()


@lru_cache(maxsize=8)
def resources(task: str, contour: str | None = None, research_version: int | None = None) -> dict:
    """Идентификаторы поставляемых ресурсов. Внешние веса сверяются при загрузке вычислителем."""
    versions = {}
    if task.startswith("section."):
        versions["atlas"] = _atlas_version()
    if task == "section.myelin" and contour != "rules":
        versions["outline"] = {p.name: io.sha256(p) for p in sorted((RESOURCES / "models").glob("outline-*.onnx"))}
    if task == "section.myelin" and research_version:
        # Сохраняем точные хэши ресурсов для воспроизводимости legacy-задач (v1–v3, 0.0.2) и миелиновых карт 0.0.4.
        legacy_skip = {"section/v4_gm.json"} | ({"section/v4.json", "sequence/model_v2.json"} if research_version <= 3 else set())
        versions["research"] = {
            rel: (io.sha256(p) if p.suffix == ".npz" else hashlib.sha256(p.read_bytes().replace(b"\r\n", b"\n")).hexdigest())
            for name in ("evidence", "section", "sequence")
            for p in sorted((RESOURCES / name).glob("*"))
            if p.suffix in (".json", ".npz", ".csv") and p.is_file() and (rel := p.relative_to(RESOURCES).as_posix()) not in legacy_skip
        }
    if task == "section.neurons" and research_version and research_version >= 4:
        versions["research"] = {
            rel: (io.sha256(p) if p.suffix == ".npz" else hashlib.sha256(p.read_bytes().replace(b"\r\n", b"\n")).hexdigest())
            for rel in ("evidence/donors.npz", "section/v4_gm.json")
            if (p := RESOURCES / rel).is_file()
        }
    if task in ("cells.segment", "section.neurons"):
        catalog = json.loads((RESOURCES / "models.json").read_text(encoding="utf-8"))
        versions["detector_catalog"] = {key: catalog[key]["sha256"] for key in ("cellpose", "stardist")}
    return versions


def used_resources(task: str, params: dict) -> dict:
    """Track only resources enabled for the recorded version and age group."""
    version = params.get("research_version")
    spec = params.get("specimen") or {}
    age_group = params.get("age_group") or (spec.get("age_group") if task == "section.neurons" else None)
    age_days = params.get("age_days") if params.get("age_days") is not None else (spec.get("age_days") if task == "section.neurons" else None)
    if age_group == "young" or (age_days is not None and int(age_days) < 180) or params.get("map_version", 1) is None:
        version = None
    return deepcopy(resources(task, params.get("contour"), version))


def provenance(task: str, params: dict) -> dict:
    age = params.get("age_group")
    age_days = params.get("age_days")
    spec = params.get("specimen") or {}
    from_project = spec.get("age_group")
    days_project = spec.get("age_days")
    if (age and age == from_project) or (age_days is not None and age_days == days_project):
        source = "project"
    elif age or age_days is not None:
        source = "parameter"
    else:
        source = "unknown"
    return {"schema": 3, "resources": used_resources(task, params),
            "age_source": source if task == "section.myelin" else "not_applied",
            "program": {"version": __version__, "build": build(), "commit": info().get("full_commit") or info()["commit"]}}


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
    frozen = params.model_dump(mode="json")
    io.write_json(ctx.out / FILE, {**provenance(task.name, frozen), "type": task.name, "params": frozen, "files": files})
