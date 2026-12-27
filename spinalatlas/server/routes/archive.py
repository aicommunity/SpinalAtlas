"""Выгрузка проектов и правок атласа одним архивом и их загрузка."""
from __future__ import annotations

import tempfile
import uuid
from pathlib import Path
from typing import Literal

from fastapi import APIRouter, Depends, File, HTTPException, Query, Request, UploadFile
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse
from starlette.background import BackgroundTask

from ...core import summary
from .. import archive
from ..access import observer, researcher
from .series import _accepted

router = APIRouter()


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
    mine, jobs = {p["id"] for p in projects}, []
    for s in (q for q in st.sections.all() if q["project"] in mine):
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
async def load(request: Request, file: UploadFile = File(...), user: dict = Depends(researcher)):
    """Загружает архив. Отчёт говорит, что появилось, что уже было и что оставлено как есть."""
    st = request.app.state
    folder = st.workspace / "state" / "uploads"
    folder.mkdir(parents=True, exist_ok=True)
    tmp = folder / f"{uuid.uuid4().hex}.zip"
    try:
        with open(tmp, "wb") as f:
            while block := await file.read(1 << 20):
                await run_in_threadpool(f.write, block)
        report, rows = await run_in_threadpool(archive.unpack, st, tmp, user["name"])
        if rows:
            try:
                await st.queue.call("POST", "/jobs/adopt", {"jobs": rows})
            except HTTPException:
                await run_in_threadpool(archive.forget, st, rows)
                raise
        return report
    finally:
        tmp.unlink(missing_ok=True)
