"""Источники знаний: список, загрузка файла, удаление, наложение на карту среза."""
from __future__ import annotations

import json
from typing import Literal

from fastapi import APIRouter, Depends, File, HTTPException, Query, Request, Response, UploadFile
from fastapi.concurrency import run_in_threadpool

from ..access import observer, researcher
from ..sources import LIMIT, pool_table, pool_table_csv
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


async def _job_overlay(request: Request, job_id: str, current: bool):
    st = request.app.state
    j = await st.queue.call("GET", f"/jobs/{_id(job_id)}")
    base_dir = st.workspace / "runs" / (j["params"].get("base") or job_id)
    run_dir = st.workspace / "runs" / job_id
    if not j["type"].startswith("section.") or not (base_dir / "result.json").is_file():
        raise HTTPException(404, "у этого расчёта нет карты")
    s = st.sections.get(j["section"])
    if not st.results.matches(j["id"], s):
        raise HTTPException(409, "связь карты со снимком не подтверждена")
    data = json.loads((base_dir / "result.json").read_text(encoding="utf-8"))
    if data["level"].get("refused") or not st.results.supported(s):
        return j, s, base_dir, run_dir, data, {"sources": [], "moved": False, "levels": {}}
    conclusion = s.get("conclusion") or {}
    accepted = conclusion.get("job") == job_id
    key = conclusion.get("source_snapshot") if accepted else None
    if accepted and not current:
        saved = await run_in_threadpool(st.sources.saved, key)
        if saved is None:
            return j, s, base_dir, run_dir, data, {"sources": [], "levels": {}, "moved": False, "mode": "missing", "accepted": True, "snapshot": key}
        return j, s, base_dir, run_dir, data, {**saved, "mode": "saved", "accepted": True, "snapshot": key}
    overlay = await run_in_threadpool(st.sources.on_map, base_dir, list(data["candidates"]), st.results.specimen(s)["species"])
    return j, s, base_dir, run_dir, data, {**overlay, "mode": "current", "accepted": accepted, "snapshot": key}


@router.get("/jobs/{job_id}/sources", dependencies=[Depends(observer)])
async def on_map(request: Request, job_id: str, current: bool = False):
    """Что источники говорят об этом уровне: пулы и пластины в пикселях снимка, по вариантам уровня."""
    _, _, _, _, _, overlay = await _job_overlay(request, job_id, current)
    return overlay


@router.get("/jobs/{job_id}/sources/pools", dependencies=[Depends(observer)])
async def pools_summary(
    request: Request,
    job_id: str,
    variant: str | None = None,
    current: bool = False,
    format: Literal["json", "csv"] = Query("json"),
):
    """Число нейронов внутри каждого мотонейронного пула (ядро 50 % и зона 90 %), группы мышц и зоны ChAT."""
    _, s, base_dir, run_dir, data, overlay = await _job_overlay(request, job_id, current)
    candidates = list(data.get("candidates") or [])
    if not candidates:
        empty = {"variant": variant or "", "has_neurons": False, "total_neurons": 0, "inside_gray": 0, "sources": []}
        return Response(pool_table_csv(empty), media_type="text/csv; charset=utf-8") if format == "csv" else empty
    chosen = variant or candidates[0]
    if chosen not in candidates:
        raise HTTPException(422, f"вариант уровня «{chosen}» не входит в этот расчёт")
    neurons_csv = run_dir / "neurons.csv" if (run_dir / "neurons.csv").is_file() else (base_dir / "neurons.csv")
    geo_path = base_dir / "contours.geojson"
    turns = 0
    if geo_path.is_file():
        try:
            turns = int(json.loads(geo_path.read_text(encoding="utf-8")).get("quarter_turns") or 0)
        except (OSError, ValueError, TypeError):
            turns = 0
    table = await run_in_threadpool(
        pool_table, neurons_csv, overlay, chosen,
        turns=turns, width=int(s.get("width") or 0), height=int(s.get("height") or 0),
    )
    if format == "csv":
        return Response(
            content=pool_table_csv(table),
            media_type="text/csv; charset=utf-8",
            headers={"Content-Disposition": f'attachment; filename="motor-pools-{job_id}-{chosen}.csv"'},
        )
    return table
