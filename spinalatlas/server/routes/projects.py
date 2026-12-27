"""Проекты: список, сведения, что сделано и что делать дальше."""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.concurrency import run_in_threadpool

from ..access import observer, researcher
from ..projects import ProjectMeta

router = APIRouter()


async def _work(request: Request) -> dict | None:
    """Последний готовый расчёт каждого среза. None — очередь сейчас недоступна."""
    try:
        return await request.app.state.queue.call("GET", "/sections")
    except HTTPException as e:
        if e.status_code != 503:
            raise
        return None


def _stale(st, s: dict, edits: dict) -> list | None:
    """Не изменились ли входы принятого расчёта."""
    try:
        return st.results.stale(s["conclusion"]["job"], s, edits)
    except (OSError, ValueError, KeyError):
        return None


def _sections(request: Request, work: dict | None) -> list[dict]:
    st = request.app.state
    animal, edits, out = {p["id"]: p["animal"] for p in st.projects.all()}, st.results.edits(), []
    for s in st.sections.all():
        w = None if work is None else work.get(s["id"], {"done": None, "open": 0, "failed": None})
        if w and w["done"] and not st.results.matches(w["done"]["id"], s):
            w["done"] = None
        if w and w["done"]:
            w["done"]["stale"] = st.results.stale(w["done"]["id"], s, edits)
        if s["conclusion"]:
            c = s["conclusion"]
            why = st.results.exclusion(c["job"], s, c.get("level"), edits)
            s = {**s, "conclusion": {**c, "stale": _stale(st, s, edits), "excluded": why}}
        out.append({**s, "animal": animal.get(s["project"], ""), "work": w})
    return out


def _count(rows: list[dict]) -> dict:
    known = [s["work"] for s in rows if s["work"] is not None]
    return {"sections": len(rows), "contours": sum(s["has_gray"] for s in rows), "computed": sum(w["done"] is not None for w in known), "open": sum(w["open"] for w in known),
            "accepted": sum(s["conclusion"] is not None and not s["conclusion"].get("excluded") for s in rows), "stale": sum(bool(w["done"] and w["done"].get("stale")) for w in known), "refused": sum(bool(w["done"] and (w["done"]["result"] or {}).get("refused")) for w in known), "no_stain": sum(not s["stain"] for s in rows)}


@router.get("/projects", dependencies=[Depends(observer)])
async def projects(request: Request):
    rows = await run_in_threadpool(_sections, request, await _work(request))
    return [{**p, "counts": _count(mine := [s for s in rows if s["project"] == p["id"]]), "covers": [s["id"] for s in mine[:3]]} for p in request.app.state.projects.all()]


@router.post("/projects", status_code=201)
def add(request: Request, meta: ProjectMeta, user: dict = Depends(researcher)):
    return request.app.state.projects.add(meta, user["name"])


@router.get("/projects/{pid}", dependencies=[Depends(observer)])
async def project(request: Request, pid: str):
    p = request.app.state.projects.get(pid)
    rows = [s for s in await run_in_threadpool(_sections, request, await _work(request)) if s["project"] == pid]
    return {**p, "counts": _count(rows), "sections": rows}


@router.put("/projects/{pid}", dependencies=[Depends(researcher)])
def update(request: Request, pid: str, meta: ProjectMeta):
    return request.app.state.projects.update(pid, meta)


@router.delete("/projects/{pid}", dependencies=[Depends(researcher)], status_code=204)
def delete(request: Request, pid: str):
    request.app.state.projects.delete(pid)
