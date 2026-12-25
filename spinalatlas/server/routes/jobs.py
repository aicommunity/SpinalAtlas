"""Задачи, их журналы и файлы результата, проверки качества."""
from __future__ import annotations

import json
import tempfile
import zipfile
from pathlib import Path
from typing import Any, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from starlette.background import BackgroundTask

from ...core import evals
from ...core.paths import use_workspace
from ...orchestrator.store import QueueError, inside
from .. import view
from ..access import RANK, observer, researcher

router = APIRouter()
# Отчёт — готовая страница. Показывается без скриптов и без доступа к сеансу пользователя
REPORT_CSP = "sandbox allow-popups; default-src 'none'; img-src data:; style-src 'unsafe-inline'"
TYPES = {".json": "application/json", ".geojson": "application/json", ".csv": "text/csv; charset=utf-8", ".html": "text/html; charset=utf-8", ".txt": "text/plain; charset=utf-8",
         ".yaml": "text/plain; charset=utf-8", ".png": "image/png", ".jpg": "image/jpeg", ".tif": "image/tiff"}


class Item(BaseModel):
    type: str
    params: dict[str, Any] = Field(default_factory=dict)
    title: Optional[str] = None
    priority: int = Field(0, ge=-10, le=10)
    after: list[int] = Field(default_factory=list)


class Submit(BaseModel):
    items: list[Item] = Field(..., min_length=1, max_length=50)


@router.get("/tasks", dependencies=[Depends(observer)])
async def task_types(request: Request):
    return await request.app.state.queue.call("GET", "/tasks")


@router.get("/jobs", dependencies=[Depends(observer)])
async def jobs(request: Request):
    allowed = {k: v for k, v in request.query_params.items() if k in ("state", "section", "group", "type", "limit", "before")}
    return await request.app.state.queue.call("GET", "/jobs", params=allowed)


@router.post("/jobs", status_code=201)
async def submit(request: Request, body: Submit, user: dict = Depends(researcher)):
    return await request.app.state.queue.call("POST", "/jobs", {**body.model_dump(), "created_by": user["name"]})


@router.get("/jobs/{job_id}", dependencies=[Depends(observer)])
async def job(request: Request, job_id: str):
    return await request.app.state.queue.call("GET", f"/jobs/{_id(job_id)}")


def _id(job_id: str) -> str:
    if not job_id.isalnum() or len(job_id) > 32:
        raise HTTPException(404, "нет такой задачи")
    return job_id


async def _own(request: Request, job_id: str, user: dict) -> str:
    """Исследователь управляет своими задачами, администратор — любыми."""
    j = await request.app.state.queue.call("GET", f"/jobs/{_id(job_id)}")
    if j["created_by"] != user["name"] and RANK[user["role"]] < RANK["admin"]:
        raise HTTPException(403, f"задачу поставил {j['created_by']}: остановить её может он или администратор")
    return job_id


@router.post("/jobs/{job_id}/cancel")
async def cancel(request: Request, job_id: str, user: dict = Depends(researcher)):
    return await request.app.state.queue.call("POST", f"/jobs/{await _own(request, job_id, user)}/cancel")


@router.post("/jobs/{job_id}/retry")
async def retry(request: Request, job_id: str, user: dict = Depends(researcher)):
    return await request.app.state.queue.call("POST", f"/jobs/{await _own(request, job_id, user)}/retry")


@router.post("/jobs/{job_id}/repeat", status_code=201)
async def repeat(request: Request, job_id: str, user: dict = Depends(researcher)):
    """Новый расчёт из тех же входов, даже если разметку или атлас с тех пор исправили."""
    st = request.app.state
    j = await st.queue.call("GET", f"/jobs/{_id(job_id)}")
    item = await run_in_threadpool(st.results.repeat, j)
    return (await st.queue.call("POST", "/jobs", {"items": [item], "created_by": user["name"]}))[0]


@router.get("/jobs/{job_id}/inputs", dependencies=[Depends(observer)])
async def inputs(request: Request, job_id: str):
    """Из чего получен результат и что с тех пор изменилось. У повтора — ещё и совпал ли он с исходным расчётом."""
    st = request.app.state
    j = await st.queue.call("GET", f"/jobs/{_id(job_id)}")
    got = st.results.frozen(job_id) if j["state"] == "done" else None
    s = next((q for q in st.sections.all() if q["id"] == j["section"]), None) if got else None
    first = j["extra"].get("repeat_of")
    return {"recorded": got and got[0], "stale": st.results.stale(job_id, s) if s else None, "repeat_of": first,
            "repeat": await run_in_threadpool(st.results.compare, first, job_id) if first and j["state"] == "done" else None}


class Again(BaseModel):
    """Пересчёт с исправленными входами. Не названное остаётся как в прежнем расчёте."""
    params: dict[str, Any] = Field(default_factory=dict)
    source: Literal["", "cells", "points"] = ""  # откуда нейроны: найденные программой или отмеченные человеком


@router.post("/jobs/{job_id}/again", status_code=201)
async def again(request: Request, job_id: str, body: Again, user: dict = Depends(researcher)):
    """Режим А: тот же расчёт на нынешних контуре, повороте, масштабе и правках атласа."""
    st = request.app.state
    j = await st.queue.call("GET", f"/jobs/{_id(job_id)}")
    if j["state"] != "done" or j["type"] not in ("section.myelin", "section.neurons"):
        raise HTTPException(409, "пересчитать можно только готовую карту пластин")
    if set(body.params) & {"image", "gray", "atlas", "cells", "points"}:
        raise HTTPException(422, "файлы входов выбирает программа")
    s = st.sections.get(j["section"])
    p = {k: v for k, v in {**j["params"], **body.params}.items() if v is not None}
    p |= st.sections.inputs(s) | {"atlas": st.atlas.snapshot()}
    item = {"type": j["type"], "title": st.sections.title(s, j["type"]), "section": s["id"]}
    if j["type"] == "section.neurons":
        if (body.source or ("points" if j["params"].get("points") else "cells")) == "points":
            p.pop("cells", None)
            p["points"] = st.sections.marked(s["id"])
        else:
            p.pop("points", None)
            if not j["params"].get("cells"):
                raise HTTPException(409, "в этом расчёте нейроны отмечены человеком, найденных программой нет")
            item["depends_on"] = [j["params"]["cells"].split("/")[1]]
    return (await st.queue.call("POST", "/jobs", {"items": [{**item, "params": p, "extra": {"after": job_id}}], "created_by": user["name"]}))[0]


@router.get("/jobs/{job_id}/map", dependencies=[Depends(observer)])
async def result_map(request: Request, job_id: str):
    """Области, контуры и нейроны результата для просмотра на снимке."""
    st = request.app.state
    j = await st.queue.call("GET", f"/jobs/{_id(job_id)}")
    p = _folder(request, job_id) / "result.json"
    if not j["type"].startswith("section.") or not p.is_file():
        raise HTTPException(404, "у этого расчёта нет карты")
    s = st.sections.get(j["section"])
    return await run_in_threadpool(view.read, p.parent, p.stat().st_mtime, s["width"], s["height"])


@router.get("/jobs/{job_id}/doubt.png", dependencies=[Depends(observer)])
def doubt(request: Request, job_id: str, limit: float = Query(0.7, ge=0, le=1)):
    p = _folder(request, job_id) / "agreement.tif"
    if not p.is_file():
        raise HTTPException(404, "у этого расчёта нет слоя сомнительных мест")
    return Response(view.doubt(p.parent, p.stat().st_mtime, round(limit, 3)), media_type="image/png", headers={"Cache-Control": "private, max-age=86400"})


@router.get("/compare/{a}/{b}", dependencies=[Depends(observer)])
def compare(request: Request, a: str, b: str):
    """Чем отличаются два расчёта: входы, параметры, уровень, области."""
    return request.app.state.results.compare(_id(a), _id(b))


@router.delete("/jobs/{job_id}", status_code=204)
async def delete(request: Request, job_id: str, user: dict = Depends(researcher)):
    await request.app.state.queue.call("DELETE", f"/jobs/{await _own(request, job_id, user)}")


@router.get("/jobs/{job_id}/log", dependencies=[Depends(observer)])
async def log(request: Request, job_id: str, attempt: Optional[int] = None, offset: int = 0):
    return await request.app.state.queue.call("GET", f"/jobs/{_id(job_id)}/log", params={"offset": offset, **({"attempt": attempt} if attempt else {})})


def _folder(request: Request, job_id: str) -> Path:
    p = request.app.state.workspace / "runs" / _id(job_id)
    if not p.is_dir():
        raise HTTPException(404, "у задачи нет результата")
    return p


@router.get("/jobs/{job_id}/files", dependencies=[Depends(observer)])
def files(request: Request, job_id: str):
    root = _folder(request, job_id)
    return [{"path": p.relative_to(root).as_posix(), "size": p.stat().st_size} for p in sorted(root.rglob("*")) if p.is_file()]


@router.get("/jobs/{job_id}/files/{path:path}", dependencies=[Depends(observer)])
def file(request: Request, job_id: str, path: str, download: bool = False):
    p = inside(_folder(request, job_id), path)
    if not p.is_file():
        raise HTTPException(404, "нет такого файла")
    kind = TYPES.get(p.suffix.lower(), "application/octet-stream")
    headers = {"Content-Security-Policy": REPORT_CSP, "X-Frame-Options": "SAMEORIGIN"} if p.suffix == ".html" else {}
    return FileResponse(p, media_type=kind, headers=headers, filename=p.name if download or kind == "application/octet-stream" else None)


@router.get("/jobs/{job_id}/archive", dependencies=[Depends(observer)])
async def archive(request: Request, job_id: str):
    root = _folder(request, job_id)

    def pack() -> Path:
        folder = request.app.state.workspace / "state" / "uploads"
        folder.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=folder, suffix=".zip", delete=False) as t:
            with zipfile.ZipFile(t, "w", zipfile.ZIP_DEFLATED) as z:
                for p in sorted(root.rglob("*")):
                    if p.is_file():
                        z.write(p, p.relative_to(root).as_posix())
            return Path(t.name)
    z = await run_in_threadpool(pack)
    return FileResponse(z, filename=f"spinalatlas-{job_id}.zip", media_type="application/zip", background=BackgroundTask(z.unlink, missing_ok=True))


@router.get("/checks", dependencies=[Depends(observer)])
async def checks(request: Request):
    """Проверки качества и последний результат каждой."""
    st = request.app.state
    done = await st.queue.call("GET", "/jobs", params={"type": "check.run", "limit": 500})
    out = []
    for name, c in evals.CHECKS.items():
        mine = [j for j in done if j["params"]["check"] == name]
        last = next((j for j in mine if j["state"] == "done"), None)
        rows = None
        if last:
            try:
                rows = json.loads((st.workspace / "runs" / last["id"] / "check.json").read_text(encoding="utf-8"))
            except (OSError, ValueError):
                pass
        with use_workspace(st.workspace):
            ready = evals.available(name)
        out.append({"name": name, "title": c.title, "about": c.about, "needs": c.needs, "ready": ready, "last": rows and {**rows, "job": last["id"], "finished_at": last["finished_at"]},
                    "active": next((j["id"] for j in mine if j["state"] in ("queued", "running", "waiting")), None)})
    return out


@router.post("/checks/{name}", status_code=201)
async def run_check(request: Request, name: str, user: dict = Depends(researcher)):
    if name not in evals.CHECKS:
        raise HTTPException(404, "нет такой проверки")
    item = {"type": "check.run", "title": f"Проверка: {evals.CHECKS[name].title}", "params": {"check": name}}
    return (await request.app.state.queue.call("POST", "/jobs", {"items": [item], "created_by": user["name"]}))[0]


__all__ = ["router", "QueueError"]
