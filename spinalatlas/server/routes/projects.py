"""Проекты: список, сведения, что сделано и что делать дальше."""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.concurrency import run_in_threadpool

from .. import questions as qmod
from ..access import observer, researcher
from ..projects import ProjectMeta
from ..questions import AnswerPatch, QuestionsBody
from ..questions import summary as questions_summary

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


def _sections(request: Request, work: dict | None, project: str | None = None) -> list[dict]:
    st = request.app.state
    if project is not None:
        p = st.projects.get(project)
        animal = {project: p["animal"]}
        items = st.sections.by_project(project)
    else:
        animal = {p["id"]: p["animal"] for p in st.projects.all()}
        items = st.sections.all()
    edits, out = st.results.edits(), []
    for s in items:
        w = None if work is None else work.get(s["id"], {"done": None, "open": 0, "failed": None})
        done_id = None
        done_stale = None
        if w and w["done"] and not st.results.matches(w["done"]["id"], s):
            w = {**w, "done": None}
        if w and w["done"]:
            done_id = w["done"]["id"]
            done_stale = st.results.stale(done_id, s, edits)
            w = {**w, "done": {**w["done"], "stale": done_stale}}
        if s["conclusion"]:
            c = s["conclusion"]
            c_stale = done_stale if done_id and c["job"] == done_id else _stale(st, s, edits)
            why = st.results.exclusion(c["job"], s, c.get("level"), edits, stale=c_stale)
            s = {**s, "conclusion": {**c, "stale": c_stale, "excluded": why}}
        out.append({**s, "animal": animal.get(s["project"], ""), "work": w})
    return out


def _count(rows: list[dict]) -> dict:
    known = [s["work"] for s in rows if s["work"] is not None]
    return {"sections": len(rows), "contours": sum(s["has_gray"] for s in rows), "computed": sum(w["done"] is not None for w in known), "open": sum(w["open"] for w in known),
            "accepted": sum(s["conclusion"] is not None and not s["conclusion"].get("excluded") for s in rows), "stale": sum(bool(w["done"] and w["done"].get("stale")) for w in known), "refused": sum(bool(w["done"] and (w["done"]["result"] or {}).get("refused")) for w in known), "no_stain": sum(not s["stain"] for s in rows)}


@router.get("/projects", dependencies=[Depends(observer)])
async def projects(request: Request):
    st = request.app.state
    rows = await run_in_threadpool(_sections, request, await _work(request))
    out = []
    for p in st.projects.all():
        mine = [s for s in rows if s["project"] == p["id"]]
        uids = {s["uid"] for s in mine}
        qsum = questions_summary(st.projects.questions(p["id"]), uids)
        out.append({**p, "counts": _count(mine), "covers": [s["id"] for s in mine[:3]], "questions": qsum})
    return out


@router.post("/projects", status_code=201)
def add(request: Request, meta: ProjectMeta, user: dict = Depends(researcher)):
    return request.app.state.projects.add(meta, user["name"])


@router.get("/projects/{pid}", dependencies=[Depends(observer)])
async def project(request: Request, pid: str):
    st = request.app.state
    p = st.projects.get(pid)
    rows = await run_in_threadpool(_sections, request, await _work(request), pid)
    qdata = st.projects.questions(pid)
    uids = {s["uid"] for s in rows}
    qsum = questions_summary(qdata, uids)
    enriched = [{**s, "questions": qmod.section_summary(qdata, s["uid"])} for s in rows]
    return {**p, "counts": _count(rows), "questions": qsum, "sections": enriched}


@router.get("/projects/{pid}/questions", dependencies=[Depends(observer)])
def get_questions(request: Request, pid: str):
    st = request.app.state
    st.projects.get(pid)
    data = st.projects.questions(pid)
    secs = st.sections.by_project(pid)
    by_uid = {s["uid"]: s for s in secs}
    resolved = []
    for entry in data.get("sections") or []:
        sec = by_uid.get(entry.get("section_uid"))
        if sec is not None:
            resolved.append({**entry, "section_id": sec["id"], "section_name": sec["name"]})
    return {**data, "sections": resolved, "summary": questions_summary(data, set(by_uid))}


@router.put("/projects/{pid}/questions")
def put_questions(request: Request, pid: str, body: QuestionsBody, user: dict = Depends(researcher)):
    st = request.app.state
    saved = st.projects.save_questions(pid, body, user["name"])
    secs = st.sections.by_project(pid)
    by_uid = {s["uid"]: s for s in secs}
    resolved = [{**e, "section_id": by_uid[e["section_uid"]]["id"], "section_name": by_uid[e["section_uid"]]["name"]} for e in saved["sections"] if e["section_uid"] in by_uid]
    return {**saved, "sections": resolved, "summary": questions_summary(saved, set(by_uid))}


@router.patch("/projects/{pid}/questions/answers")
def patch_question_answers(request: Request, pid: str, body: AnswerPatch, user: dict = Depends(researcher)):
    st = request.app.state
    saved = st.projects.answer_questions(pid, body, user["name"])
    secs = st.sections.by_project(pid)
    by_uid = {s["uid"]: s for s in secs}
    resolved = [{**e, "section_id": by_uid[e["section_uid"]]["id"], "section_name": by_uid[e["section_uid"]]["name"]} for e in saved["sections"] if e["section_uid"] in by_uid]
    return {**saved, "sections": resolved, "summary": questions_summary(saved, set(by_uid))}


@router.post("/projects/{pid}/questions/template", status_code=201)
def create_questions_template(request: Request, pid: str, overwrite: bool = Query(False), user: dict = Depends(researcher)):
    st = request.app.state
    saved = st.projects.init_questions(pid, user["name"], overwrite=overwrite)
    secs = st.sections.by_project(pid)
    by_uid = {s["uid"]: s for s in secs}
    resolved = [{**e, "section_id": by_uid[e["section_uid"]]["id"], "section_name": by_uid[e["section_uid"]]["name"]} for e in saved["sections"] if e["section_uid"] in by_uid]
    return {**saved, "sections": resolved, "summary": questions_summary(saved, set(by_uid))}


@router.put("/projects/{pid}", dependencies=[Depends(researcher)])
def update(request: Request, pid: str, meta: ProjectMeta):
    return request.app.state.projects.update(pid, meta)


@router.delete("/projects/{pid}", dependencies=[Depends(researcher)], status_code=204)
def delete(request: Request, pid: str, cascade: bool = Query(False)):
    request.app.state.projects.delete(pid, cascade=cascade)
