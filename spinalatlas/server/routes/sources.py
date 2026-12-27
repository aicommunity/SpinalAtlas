"""Источники знаний: список, загрузка файла, удаление, наложение на карту среза."""
from __future__ import annotations

import json

from fastapi import APIRouter, Depends, File, HTTPException, Request, UploadFile
from fastapi.concurrency import run_in_threadpool

from ..access import observer, researcher
from ..sources import LIMIT
from .jobs import _id

router = APIRouter()


@router.get("/sources", dependencies=[Depends(observer)])
def sources(request: Request):
    return request.app.state.sources.all()


@router.post("/sources", dependencies=[Depends(researcher)], status_code=201)
async def add(request: Request, file: UploadFile = File(...)):
    """Файл источника с тем же именем заменяет прежний."""
    return await run_in_threadpool(request.app.state.sources.add, await file.read(LIMIT + 1))


@router.delete("/sources/{sid}", dependencies=[Depends(researcher)], status_code=204)
def delete(request: Request, sid: str):
    request.app.state.sources.delete(sid)


@router.get("/jobs/{job_id}/sources", dependencies=[Depends(observer)])
async def on_map(request: Request, job_id: str, current: bool = False):
    """Что источники говорят об этом уровне: пулы и пластины в пикселях снимка, по вариантам уровня."""
    st = request.app.state
    j = await st.queue.call("GET", f"/jobs/{_id(job_id)}")
    p = st.workspace / "runs" / (j["params"].get("base") or job_id)  # у карты с правкой границ совмещение исходного расчёта
    if not j["type"].startswith("section.") or not (p / "result.json").is_file():
        raise HTTPException(404, "у этого расчёта нет карты")
    s = st.sections.get(j["section"])
    if not st.results.matches(j["id"], s):
        raise HTTPException(409, "связь карты со снимком не подтверждена")
    data = json.loads((p / "result.json").read_text(encoding="utf-8"))
    if data["level"].get("refused") or not st.results.supported(s):
        return {"sources": [], "moved": False, "levels": {}}
    conclusion = s.get("conclusion") or {}
    accepted = conclusion.get("job") == job_id
    key = conclusion.get("source_snapshot") if accepted else None
    if accepted and not current:
        saved = await run_in_threadpool(st.sources.saved, key)
        if saved is None:
            return {"sources": [], "levels": {}, "moved": False, "mode": "missing", "accepted": True, "snapshot": key}
        return {**saved, "mode": "saved", "accepted": True, "snapshot": key}
    overlay = await run_in_threadpool(st.sources.on_map, p, list(data["candidates"]), st.results.specimen(s)["species"])
    return {**overlay, "mode": "current", "accepted": accepted, "snapshot": key}
