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
from ...core.segment import NotFound
from ...tasks.builtin import Segment
from ..access import observer, researcher
from ..archive_choices import version_key
from ..questions import section_summary as questions_section_summary
from ..sections import Meta

router = APIRouter()


class Point(BaseModel):
    x: float
    y: float
    sure: bool = True


class Gray(BaseModel):
    """Контур серого вещества в пикселях снимка, повёрнутого на quarter_turns."""
    xy: list[tuple[float, float]] = Field(..., min_length=3, max_length=20000)
    canal: Optional[tuple[float, float]] = None  # центральный канал и край среза — только если человек поправил найденное программой
    cord: Optional[list[tuple[float, float]]] = Field(None, min_length=3, max_length=20000)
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


class Conclusion(BaseModel):
    """Какой расчёт принят и какой сегмент человек считает верным. Пустой job отзывает заключение."""
    job: str = Field("", max_length=32)
    level: Optional[Segment] = None
    note: str = Field("", max_length=4000)
    base: Optional[int] = None


class CalibrateBody(BaseModel):
    job: Optional[str] = None
    tol: float = Field(15.0, gt=0, le=200)


class Process(BaseModel):
    pipeline: Literal["myelin", "neurons", "neurons-from-cells", "neurons-from-points"]
    params: dict[str, Any] = Field(default_factory=dict)
    cells: dict[str, Any] = Field(default_factory=dict)
    cells_job: Optional[str] = None
    priority: int = Field(0, ge=-10, le=10)


@router.get("/sections", dependencies=[Depends(observer)])
def sections(request: Request):
    st = request.app.state
    animal = {p["id"]: p["animal"] for p in st.projects.all()}
    return [{**s, "animal": animal.get(s["project"], "")} for s in st.sections.all()]


def _view(st, s: dict) -> dict:
    p = st.projects.get(s["project"])
    q = questions_section_summary(st.projects.questions(s["project"]), s["uid"])
    return {**s, "animal": p["animal"], "species": p.get("species", ""), "age_group": p.get("age_group", ""), "project_name": p["name"], "questions": q}


def _place(st, meta: Meta, user: dict) -> Meta:
    """Срез всегда в проекте: в названном, в проекте своего животного или в общем «Без животного»."""
    if meta.project:
        st.projects.get(meta.project)
        return meta
    return meta.model_copy(update={"project": st.projects.for_animal(meta.animal, user["name"])["id"]})


@router.post("/sections", status_code=201)
async def add(request: Request, file: UploadFile = File(...), meta: str = Form("{}"), user: dict = Depends(researcher)):
    st = request.app.state
    try:
        data = json.loads(meta)
        data.setdefault("name", (file.filename or "срез").rsplit(".", 1)[0][:120])
        parsed = Meta.model_validate(data)
    except (ValueError, ValidationError) as e:
        raise HTTPException(422, f"описание среза: {e}") from e
    if parsed.project:
        st.projects.get(parsed.project)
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
        created = await run_in_threadpool(
            lambda: st.sections.add(tmp, file.filename or "срез.jpg", parsed, user["name"], resolve_project=lambda m: _place(st, m, user))
        )
        return _view(st, created)
    finally:
        tmp.unlink(missing_ok=True)


@router.get("/sections/{sid}", dependencies=[Depends(observer)])
def section(request: Request, sid: str):
    return _view(request.app.state, request.app.state.sections.get(sid))


@router.put("/sections/{sid}")
def update(request: Request, sid: str, meta: Meta, user: dict = Depends(researcher)):
    st = request.app.state
    if meta.project:
        st.projects.get(meta.project)
    return _view(st, st.sections.update(sid, meta, user["name"]))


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


@router.get("/sections/{sid}/tiles/info", dependencies=[Depends(observer)])
def tiles_info(request: Request, sid: str, turns: int = Query(0, ge=0, le=3)):
    """Геометрия пирамиды тайлов для крупных снимков (> 4096 px)."""
    return request.app.state.tiles.info(sid, turns)


@router.get("/sections/{sid}/tiles/{z}/{x}/{y}.jpg", dependencies=[Depends(observer)])
async def tile_image(request: Request, sid: str, z: int, x: int, y: int, turns: int = Query(0, ge=0, le=3)):
    """Один тайл 512×512 уровня z с кэшированием на диске и single-flight."""
    path = await run_in_threadpool(request.app.state.tiles.tile, sid, z, x, y, turns)
    return FileResponse(path, media_type="image/jpeg", headers={"Cache-Control": "private, max-age=86400"})


@router.get("/sections/{sid}/gray", dependencies=[Depends(observer)])
def gray(request: Request, sid: str):
    return request.app.state.sections.annotation(sid, "gray")


@router.put("/sections/{sid}/gray")
def save_gray(request: Request, sid: str, body: Gray, user: dict = Depends(researcher)):
    data = {k: v for k, v in body.model_dump(exclude={"base"}).items() if v is not None}
    return request.app.state.sections.save_annotation(sid, "gray", data, user["name"], body.base)


@router.get("/sections/{sid}/points", dependencies=[Depends(observer)])
def points(request: Request, sid: str):
    return request.app.state.sections.annotation(sid, "points")


@router.put("/sections/{sid}/points")
def save_points(request: Request, sid: str, body: Points, user: dict = Depends(researcher)):
    return request.app.state.sections.save_annotation(sid, "points", body.model_dump(exclude={"base"}), user["name"], body.base)


@router.get("/sections/{sid}/control", dependencies=[Depends(observer)])
def control(request: Request, sid: str):
    return request.app.state.sections.annotation(sid, "control")


@router.put("/sections/{sid}/control")
def save_control(request: Request, sid: str, body: Points, user: dict = Depends(researcher)):
    """Участки, где человек отметил все нейроны: по ним видно, насколько программа права на этом снимке."""
    return request.app.state.sections.save_annotation(sid, "control", body.model_dump(exclude={"base"}), user["name"], body.base)


@router.delete("/sections/{sid}/{kind}", status_code=204)
def delete_annotation(request: Request, sid: str, kind: Literal["gray", "points", "control", "borders"], user: dict = Depends(researcher)):
    """Сбрасывает ручную разметку, сохранив её копию в истории версий."""
    request.app.state.sections.delete_annotation(sid, kind, user["name"])


@router.get("/sections/{sid}/score", dependencies=[Depends(observer)])
async def scored(request: Request, sid: str, job: Optional[str] = None, tol: float = Query(15.0, gt=0, le=200)):
    """Точность, полнота и F1 поиска нейронов на размеченных участках. Без job — по последнему поиску."""
    st = request.app.state
    d = st.sections.annotation(sid, "control")
    if not d or not d.get("areas"):
        raise HTTPException(409, "сначала выделите участок и отметьте в нём все нейроны")
    found = await st.queue.call("GET", "/jobs", params={"section": sid, "type": "cells.segment", "state": "done", "limit": 100})
    s = st.sections.get(sid)
    found = [q for q in found if st.results.matches(q["id"], s)]
    j = next((q for q in found if not job or q["id"] == job), None)
    if j is None:
        raise HTTPException(409, "на этом срезе ещё нет законченного поиска нейронов")
    return {"job": j["id"], "jobs": [{"id": q["id"], "seq": q["seq"], "cells": (q["result"] or {}).get("cells")} for q in found], **await run_in_threadpool(st.results.score, j["id"], d, tol)}


@router.post("/sections/{sid}/calibrate", dependencies=[Depends(observer)])
async def calibrate(request: Request, sid: str, body: CalibrateBody = CalibrateBody()):
    """Автокалибровка порогов (min_dark, min_area) поиска нейронов по контрольным участкам control.json."""
    st = request.app.state
    d = st.sections.annotation(sid, "control")
    if not d or not d.get("areas"):
        raise HTTPException(409, "сначала выделите участок и отметьте в нём все нейроны")
    found = await st.queue.call("GET", "/jobs", params={"section": sid, "type": "cells.segment", "state": "done", "limit": 100})
    s = st.sections.get(sid)
    found = [q for q in found if st.results.matches(q["id"], s)]
    j = next((q for q in found if not body.job or q["id"] == body.job), None)
    if j is None:
        raise HTTPException(409, "на этом срезе ещё нет законченного поиска нейронов")
    raw_params = dict(j.get("params") or {})
    base_cells = {k: v for k, v in raw_params.items() if k not in ("image", "specimen", "um_per_px")}
    res = await run_in_threadpool(st.results.calibrate, j["id"], s, d, body.tol, raw_params)
    return {"job": j["id"], "base_cells": base_cells, **res}


@router.put("/sections/{sid}/conclusion")
async def conclude(request: Request, sid: str, body: Conclusion, user: dict = Depends(researcher)):
    st = request.app.state
    async with st.conclusion_lock:
        if body.job:
            j = await st.queue.call("GET", f"/jobs/{body.job}") if body.job.isalnum() else {}
            if j.get("section") != sid or j.get("state") != "done" or not j.get("type", "").startswith("section."):
                raise HTTPException(422, "принять можно только готовую карту этого среза")
            if body.level is None:
                raise HTTPException(422, "укажите окончательный сегмент")
            if (j.get("result") or {}).get("refused"):
                raise HTTPException(409, "отказ от карты: исправьте входы и повторите расчёт")

        def save():
            with st.sections.lock:
                current = st.sections.get(sid)
                if body.job and (why := st.results.exclusion(body.job, current, body.level)):
                    raise HTTPException(409, why)
                data = body.model_dump(exclude={"base"})
                if body.job:
                    run = st.results.folder(st.results.base(j))
                    data["source_snapshot"] = st.sources.freeze(run, st.results.specimen(current)["species"])
                return st.sections.save_annotation(sid, "conclusion", data, user["name"], body.base)
        return await run_in_threadpool(save)


@router.get("/sections/{sid}/contour", dependencies=[Depends(observer)])
async def found(request: Request, sid: str):
    """Контуры, которые находит программа: с них удобно начинать правку. Ничего не сохраняет."""
    st = request.app.state
    s = st.sections.get(sid)
    jobs = await st.queue.call("GET", "/jobs", params={"section": sid, "type": "cells.segment", "state": "done", "limit": 1}) if s["stain"] == "neun" else []
    jobs = [j for j in jobs if st.results.matches(j["id"], s)]
    try:
        return await run_in_threadpool(st.sections.contour, sid, jobs[0]["id"] if jobs else None)
    except NotFound as e:
        raise HTTPException(422, str(e)) from e


@router.get("/sections/{sid}/versions/{kind}", dependencies=[Depends(observer)])
def versions(request: Request, sid: str, kind: Literal["gray", "points", "control", "borders", "conclusion"]):
    """В двух ветках возможен один номер. У каждой записи есть ещё ключ содержимого."""
    sections = request.app.state.sections
    active = sections.annotation(sid, kind)
    return [{"revision": v.get("revision") or 0, "key": version_key(v), "active": v == active,
             "author": v.get("author"), "updated_at": v.get("updated_at"), "note": v.get("note", ""), "count": len(v.get("points") or v.get("xy") or v.get("lines") or [])}
            for v in sections.versions(sid, kind)]


@router.get("/sections/{sid}/versions/{kind}/{revision}", dependencies=[Depends(observer)])
def version(request: Request, sid: str, kind: Literal["gray", "points", "control", "borders", "conclusion"], revision: int, key: str | None = None):
    sections = request.app.state.sections
    active = sections.annotation(sid, kind)
    matches = [v for v in sections.versions(sid, kind) if (v.get("revision") or 0) == revision and (key is None or version_key(v) == key)]
    found = active if active in matches else next(iter(matches), None)
    if found is None:
        raise HTTPException(404, "нет такой версии разметки")
    return found


@router.get("/pipelines", dependencies=[Depends(observer)])
def pipelines():
    """Что можно сделать со срезом. Поля, которые заполняет сервер, из форм убраны."""
    def form(name: str, hidden: tuple) -> dict:
        s = tasks.schema(tasks.get(name))["params"]
        return {**s, "properties": {k: v for k, v in s["properties"].items() if k not in hidden}, "required": [k for k in s.get("required", []) if k not in hidden]}
    base = ("name", "image", "specimen", "um_per_px", "level_from", "level_to", "position")
    n = form("section.neurons", (*base, "cells", "points", "gray", "atlas", "quarter_turns"))
    return [{"name": "myelin", "title": "Карта пластин по миелину", "stain": "myelin", "about": tasks.get("section.myelin").about, "params": form("section.myelin", (*base, "gray", "atlas", "quarter_turns", "age_group", "age_days")), "cells": None},
            {"name": "neurons", "title": "Нейроны по пластинам", "stain": "neun", "about": "Поиск нейронов сетями, затем сегмент, пластины и таблица нейронов. Нужен вычислитель с нейросетями",
             "params": n, "cells": form("cells.segment", ("image", "specimen", "um_per_px"))},
            {"name": "neurons-from-cells", "title": "Нейроны по пластинам, клетки уже найдены", "stain": "neun", "about": "Повторяет расчёт на готовом результате поиска нейронов", "params": n, "cells": None},
            {"name": "neurons-from-points", "title": "Нейроны по пластинам, отмеченные человеком", "stain": "neun", "about": "Считает нейроны, которые вы отметили на снимке сами. Спорные точки не входят", "params": n, "cells": None}]


@router.post("/sections/{sid}/process", status_code=201)
async def process(request: Request, sid: str, body: Process, user: dict = Depends(researcher)):
    st = request.app.state
    s = st.sections.get(sid)
    base = {**body.params, **st.sections.inputs(s), "atlas": st.atlas.snapshot(), "specimen": st.results.specimen(s)}
    base.pop("map_version", None)  # Прежняя версия допустима только при точном повторе старых входов.
    base.pop("research_version", None)
    common = {"section": sid, "priority": body.priority}
    title = lambda kind: {"type": kind, "title": st.sections.title(s, kind), **common}
    if body.pipeline == "myelin":  # возраст из проекта главнее: выбрать его для одного расчёта можно, только если в проекте он не назван
        base["age_group"] = st.results.age(s) or (base.get("age_group") if st.results.supported(s) else None)
        proj_days = st.results.age_days(s)
        if proj_days is not None:
            base["age_days"] = proj_days
        elif not st.results.supported(s):
            base.pop("age_days", None)
        items = [{**title("section.myelin"), "params": base}]
    elif body.pipeline == "neurons":
        items = [{**title("cells.segment"), "params": {**body.cells, "image": s["image"], "um_per_px": s["um_per_px"], "specimen": base["specimen"]}},
                 {**title("section.neurons"), "params": {**base, "cells": "@0/cells.npz"}, "after": [0]}]
    elif body.pipeline == "neurons-from-points":
        items = [{**title("section.neurons"), "params": {**base, "points": st.sections.marked(sid)}}]
    else:
        job = (await st.queue.call("GET", f"/jobs/{body.cells_job}")) if body.cells_job else None
        if not job or job["type"] != "cells.segment" or job["state"] != "done" or job["section"] != sid:
            raise HTTPException(422, "выберите законченный поиск нейронов на этом срезе")
        if not st.results.matches(job["id"], s):
            raise HTTPException(409, "поиск нейронов не связан с текущим снимком")
        items = [{**title("section.neurons"), "params": {**base, "cells": f"runs/{job['id']}/cells.npz"}, "depends_on": [job["id"]]}]
    return await st.queue.call("POST", "/jobs", {"items": items, "created_by": user["name"]})
