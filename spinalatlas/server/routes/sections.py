"""Срезы, разметка и запуск обработки."""
from __future__ import annotations

import json
import uuid
from typing import Any, Literal, Optional

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field, ValidationError

from ... import tasks
from ..access import observer, researcher
from ..sections import Meta

router = APIRouter()


class Point(BaseModel):
    x: float
    y: float
    sure: bool = True


class Gray(BaseModel):
    """Контур серого вещества в пикселях снимка, повёрнутого на quarter_turns."""
    xy: list[tuple[float, float]] = Field(..., min_length=3, max_length=20000)
    quarter_turns: int = Field(0, ge=0, le=3)
    status: Literal["обведено человеком", "черновик"] = "обведено человеком"
    base: Optional[int] = None


class Area(BaseModel):
    """Участок снимка, размеченный целиком: только в таких участках можно считать пропуски."""
    name: str = Field(..., min_length=1, max_length=40)
    x: float
    y: float
    width: float = Field(..., gt=0)
    height: float = Field(..., gt=0)


class Points(BaseModel):
    points: list[Point] = Field(..., max_length=200_000)
    areas: list[Area] = Field(default_factory=list, max_length=1000)
    base: Optional[int] = None


class Process(BaseModel):
    pipeline: Literal["myelin", "neurons", "neurons-from-cells"]
    params: dict[str, Any] = Field(default_factory=dict)
    cells: dict[str, Any] = Field(default_factory=dict)
    cells_job: Optional[str] = None
    priority: int = Field(0, ge=-10, le=10)


@router.get("/sections", dependencies=[Depends(observer)])
def sections(request: Request):
    return request.app.state.sections.all()


@router.post("/sections", status_code=201)
async def add(request: Request, file: UploadFile = File(...), meta: str = Form("{}"), user: dict = Depends(researcher)):
    st = request.app.state
    try:
        data = json.loads(meta)
        data.setdefault("name", (file.filename or "срез").rsplit(".", 1)[0][:120])
        parsed = Meta.model_validate(data)
    except (ValueError, ValidationError) as e:
        raise HTTPException(422, f"описание среза: {e}") from e
    folder = st.workspace / "state" / "uploads"
    folder.mkdir(parents=True, exist_ok=True)
    tmp, size = folder / uuid.uuid4().hex, 0
    try:
        with open(tmp, "wb") as f:
            while block := await file.read(1 << 20):
                size += len(block)
                if size > st.settings.max_upload_mb << 20:
                    raise HTTPException(413, f"файл больше {st.settings.max_upload_mb} МБ")
                await run_in_threadpool(f.write, block)
        return await run_in_threadpool(st.sections.add, tmp, file.filename or "срез.jpg", parsed, user["name"])
    finally:
        tmp.unlink(missing_ok=True)


@router.get("/sections/{sid}", dependencies=[Depends(observer)])
def section(request: Request, sid: str):
    return request.app.state.sections.get(sid)


@router.put("/sections/{sid}", dependencies=[Depends(researcher)])
def update(request: Request, sid: str, meta: Meta):
    return request.app.state.sections.update(sid, meta)


@router.delete("/sections/{sid}", dependencies=[Depends(researcher)], status_code=204)
def delete(request: Request, sid: str):
    request.app.state.sections.delete(sid)


@router.get("/sections/{sid}/image", dependencies=[Depends(observer)])
def image(request: Request, sid: str, width: Optional[int] = Query(None, ge=32, le=20000), turns: int = Query(0, ge=0, le=3)):
    s = request.app.state.sections
    d = s.get(sid)
    if width is None and turns == 0 and d["file"].endswith((".jpg", ".jpeg", ".png")):
        return FileResponse(s.ws / d["image"])
    return FileResponse(s.view(sid, width or 4000, turns), headers={"Cache-Control": "private, max-age=86400"})


@router.get("/sections/{sid}/gray", dependencies=[Depends(observer)])
def gray(request: Request, sid: str):
    return request.app.state.sections.annotation(sid, "gray")


@router.put("/sections/{sid}/gray")
def save_gray(request: Request, sid: str, body: Gray, user: dict = Depends(researcher)):
    data = body.model_dump(exclude={"base"})
    return request.app.state.sections.save_annotation(sid, "gray", data, user["name"], body.base)


@router.get("/sections/{sid}/points", dependencies=[Depends(observer)])
def points(request: Request, sid: str):
    return request.app.state.sections.annotation(sid, "points")


@router.put("/sections/{sid}/points")
def save_points(request: Request, sid: str, body: Points, user: dict = Depends(researcher)):
    return request.app.state.sections.save_annotation(sid, "points", body.model_dump(exclude={"base"}), user["name"], body.base)


@router.get("/pipelines", dependencies=[Depends(observer)])
def pipelines():
    """Что можно сделать со срезом. Поля, которые заполняет сервер, из форм убраны."""
    def form(name: str, hidden: tuple) -> dict:
        s = tasks.schema(tasks.get(name))["params"]
        return {**s, "properties": {k: v for k, v in s["properties"].items() if k not in hidden}, "required": [k for k in s.get("required", []) if k not in hidden]}
    base = ("name", "image", "um_per_px")
    n = form("section.neurons", (*base, "cells", "gray", "quarter_turns"))
    return [{"name": "myelin", "title": "Карта пластин по миелину", "stain": "myelin", "about": tasks.get("section.myelin").about, "params": form("section.myelin", base), "cells": None},
            {"name": "neurons", "title": "Нейроны по пластинам", "stain": "neun", "about": "Поиск нейронов сетями, затем уровень, пластины и таблица нейронов. Нужен вычислитель с нейросетями",
             "params": n, "cells": form("cells.segment", ("image",))},
            {"name": "neurons-from-cells", "title": "Нейроны по пластинам, клетки уже найдены", "stain": "neun", "about": "Повторяет расчёт на готовом результате поиска нейронов", "params": n, "cells": None}]


@router.post("/sections/{sid}/process", status_code=201)
async def process(request: Request, sid: str, body: Process, user: dict = Depends(researcher)):
    st = request.app.state
    s = st.sections.get(sid)
    base = {**body.params, "name": s["name"], "image": s["image"], "um_per_px": s["um_per_px"]}
    common = {"section": sid, "priority": body.priority}
    if body.pipeline == "myelin":
        items = [{"type": "section.myelin", "title": f"{s['name']}: карта пластин", "params": base, **common}]
    else:
        g = st.sections.annotation(sid, "gray")
        turns = s["quarter_turns"]
        if g and g["quarter_turns"] != turns:
            raise HTTPException(409, "контур серого вещества обведён при другом повороте снимка: обведите его заново или верните прежний поворот")
        base |= {"quarter_turns": turns, "gray": f"annotations/{sid}/gray.json" if g else None}
        last = {"type": "section.neurons", "title": f"{s['name']}: нейроны по пластинам", **common}
        if body.pipeline == "neurons":
            items = [{"type": "cells.segment", "title": f"{s['name']}: поиск нейронов", "params": {**body.cells, "image": s["image"]}, **common},
                     {**last, "params": {**base, "cells": "@0/cells.npz"}, "after": [0]}]
        else:
            job = (await st.queue.call("GET", f"/jobs/{body.cells_job}")) if body.cells_job else None
            if not job or job["type"] != "cells.segment" or job["state"] != "done" or job["section"] != sid:
                raise HTTPException(422, "выберите законченный поиск нейронов на этом срезе")
            items = [{**last, "params": {**base, "cells": f"runs/{job['id']}/cells.npz"}, "depends_on": [job["id"]]}]
    return await st.queue.call("POST", "/jobs", {"items": items, "created_by": user["name"]})
