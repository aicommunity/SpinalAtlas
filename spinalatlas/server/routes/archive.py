"""Выгрузка проектов и правок атласа одним архивом и их загрузка."""
from __future__ import annotations

import json
import re
import tempfile
import time
import uuid
from pathlib import Path
from typing import Literal, Optional

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse
from starlette.background import BackgroundTask

from ...core import summary
from .. import archive
from ..access import observer, researcher
from ..archive_choices import MAX_CHOICES
from .series import _accepted

router = APIRouter()
STAGING_TTL_S = 1800  # временная копия архива после preview хранится 30 минут


def _staged_dir(ws: Path, *, create: bool = False) -> Path:
    d = ws / "state" / "staged"
    if create:
        d.mkdir(parents=True, exist_ok=True)
    return d


def _cleanup_staged(ws: Path, now: float | None = None) -> None:
    now = time.time() if now is None else now
    root = _staged_dir(ws)
    if not root.is_dir():
        return
    for meta in root.glob("*.json"):
        try:
            info = json.loads(meta.read_text(encoding="utf-8"))
            expired = now - float(info.get("created_at") or 0) > STAGING_TTL_S
        except (OSError, ValueError, TypeError):
            expired = True
        if expired:
            meta.unlink(missing_ok=True)
            meta.with_suffix(".zip").unlink(missing_ok=True)
    for z in root.glob("*.zip"):
        if not z.with_suffix(".json").is_file():
            try:
                if now - z.stat().st_mtime > STAGING_TTL_S:
                    z.unlink(missing_ok=True)
            except OSError:
                pass


def _resolve_staged(ws: Path, staging_id: str, username: str) -> tuple[Path, Path]:
    if not re.fullmatch(r"[a-f0-9]{32}", staging_id):
        raise HTTPException(422, "недопустимый идентификатор временной копии архива")
    _cleanup_staged(ws)
    root = _staged_dir(ws)
    z, meta = root / f"{staging_id}.zip", root / f"{staging_id}.json"
    if not z.is_file() or not meta.is_file():
        raise HTTPException(404, "временная копия архива устарела, выберите файл заново")
    try:
        info = json.loads(meta.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise HTTPException(404, "временная копия архива устарела, выберите файл заново") from exc
    if info.get("user") != username:
        raise HTTPException(403, "эта временная копия архива принадлежит другому пользователю")
    return z, meta


async def _history(st, section: dict, all_runs: bool) -> list[dict]:
    jobs, query = [], {"section": section["id"], "state": "done", "limit": 500}
    while True:
        page = await st.queue.call("GET", "/jobs", params=query)
        if page and "before" in query and page[0]["seq"] >= query["before"]:
            raise HTTPException(409, "история расчётов изменилась во время переноса, повторите выгрузку")
        jobs.extend(j for j in page if j["type"].startswith(archive.TYPES))
        if len(page) < query["limit"]:
            break
        query["before"] = page[-1]["seq"]
    accepted = {section["conclusion"]["job"]} if section["conclusion"] else set()
    return archive.needed(jobs, accepted, all_runs=all_runs)


@router.get("/archive")
async def export(request: Request, project: list[str] = Query([], max_length=500), atlas: bool = False, runs: Literal["last", "all"] = "last", about: str = Query("", max_length=2000), user: dict = Depends(observer)):
    """Снимки, разметка с историей, расчёты и порядок серии. runs=last — принятые и последние расчёты, all — все."""
    st = request.app.state
    projects = [st.projects.get(p) for p in dict.fromkeys(project)]
    if not projects and not atlas:
        raise HTTPException(422, "выберите проект или правки атласа")
    jobs = []
    for p in projects:
        for s in st.sections.by_project(p["id"]):
            jobs += await _history(st, s, runs == "all")

    def make() -> Path:
        folder = st.workspace / "state" / "uploads"
        folder.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=folder, suffix=".zip", delete=False) as t:
            pass
        try:
            tables = {p["id"]: summary.table(rows) for p in projects if (rows := _accepted(st, p))}
            archive.pack(st, Path(t.name), projects, jobs, user["name"], tables, atlas, about)
            return Path(t.name)
        except BaseException:
            Path(t.name).unlink(missing_ok=True)
            raise
    z = await run_in_threadpool(make)
    name = archive.safe(projects[0]["name"]) if len(projects) == 1 else "SpinalAtlas, проекты" if projects else "SpinalAtlas, правки атласа"
    return FileResponse(z, filename=f"{name}.zip", media_type="application/zip", background=BackgroundTask(z.unlink, missing_ok=True))


@router.post("/archive", status_code=201)
async def load(request: Request, file: Optional[UploadFile] = File(None), staging_id: Optional[str] = Form(None),
               preview: bool = False, resolutions: str = Form("{}", max_length=1 << 20),
               inspect: str | None = Query(None, pattern=r"^[a-f0-9]{64}$"),
               user: dict = Depends(researcher)):
    """Загружает архив. При preview возвращает staging_id, чтобы не передавать большой ZIP повторно."""
    try:
        choices = json.loads(resolutions)
    except (ValueError, RecursionError) as exc:
        raise HTTPException(422, "решения о версиях должны быть объектом JSON") from exc
    if not isinstance(choices, dict) or len(choices) > MAX_CHOICES or any(not re.fullmatch(r"[a-f0-9]{64}", k) or v not in ("current", "incoming") for k, v in choices.items()):
        raise HTTPException(422, "укажите для каждой развилки current или incoming")
    if inspect and not preview:
        raise HTTPException(422, "сравнение версий доступно только при предварительном просмотре")
    if file is None and not staging_id:
        raise HTTPException(422, "приложите файл архива или укажите staging_id")
    st = request.app.state
    folder = st.workspace / "state" / "uploads"
    folder.mkdir(parents=True, exist_ok=True)
    if file is None and staging_id:
        staged_zip, staged_meta = _resolve_staged(st.workspace, staging_id, user["name"])
        with tempfile.TemporaryDirectory(dir=folder) as work:
            data = await run_in_threadpool(archive.unpack, staged_zip, Path(work))
            out = await st.transfer.apply(data, user["name"], preview, choices, inspect)
        if not preview:
            staged_zip.unlink(missing_ok=True)
            staged_meta.unlink(missing_ok=True)
        return out
    _cleanup_staged(st.workspace)
    tmp, size = folder / f"{uuid.uuid4().hex}.zip", 0
    limit = st.settings.max_archive_mb << 20
    staged_kept = False
    try:
        with open(tmp, "wb") as f:
            while block := await file.read(1 << 20):
                size += len(block)
                if size > limit:
                    raise HTTPException(413, f"архив больше {st.settings.max_archive_mb} МБ")
                await run_in_threadpool(f.write, block)
        with tempfile.TemporaryDirectory(dir=folder) as work:
            data = await run_in_threadpool(archive.unpack, tmp, Path(work))
            out = await st.transfer.apply(data, user["name"], preview, choices, inspect)
        if preview and not inspect and isinstance(out, dict):
            sid = uuid.uuid4().hex
            sdir = _staged_dir(st.workspace, create=True)
            tmp.replace(sdir / f"{sid}.zip")
            (sdir / f"{sid}.json").write_text(json.dumps({"user": user["name"], "created_at": time.time()}), encoding="utf-8")
            staged_kept = True
            return {**out, "staging_id": sid}
        return out
    finally:
        if not staged_kept:
            tmp.unlink(missing_ok=True)
