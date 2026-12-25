"""Атлас: просмотр 84 позиций и правка границ."""
from __future__ import annotations

from fastapi import APIRouter, Depends, Request, Response
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from ...core.segments import about
from ..access import observer, researcher

router = APIRouter()
Line = list[tuple[float, float]]


class Drawing(BaseModel):
    lines: list[Line] = Field(..., max_length=500)
    virtual: list[Line] = Field(default_factory=list, max_length=500)
    labels: list[tuple[str, float, float]] = Field(..., max_length=500)


class Save(Drawing):
    reviewed: bool = False
    revision: int = 0


class Snap(BaseModel):
    points: Line
    closed: bool = False


@router.get("/atlas", dependencies=[Depends(observer)])
def positions(request: Request):
    return request.app.state.atlas.list()


@router.get("/atlas/about", dependencies=[Depends(observer)])
def which():
    """Какой это атлас: имя, вид животного, источник, позиции и сегменты по порядку."""
    return about()


@router.get("/atlas/{pid}", dependencies=[Depends(observer)])
def position(request: Request, pid: str):
    return request.app.state.atlas.get(pid)


@router.get("/atlas/{pid}/preview", dependencies=[Depends(observer)])
def preview(request: Request, pid: str):
    """Картинка для списка. Адрес с ?v=версия меняется вместе с правкой, поэтому браузер может её хранить."""
    return Response(request.app.state.atlas.preview(pid), media_type="image/svg+xml", headers={"Cache-Control": "private, max-age=604800"})


@router.get("/atlas/{pid}/plate", dependencies=[Depends(observer)])
def plate(request: Request, pid: str):
    return FileResponse(request.app.state.atlas.plate(pid), headers={"Cache-Control": "private, max-age=604800"})


@router.post("/atlas/{pid}/snap", dependencies=[Depends(researcher)])
def snap(request: Request, pid: str, body: Snap):
    return {"points": request.app.state.atlas.snap(pid, body.points, body.closed)}


@router.post("/atlas/{pid}/check", dependencies=[Depends(researcher)])
def check(request: Request, pid: str, body: Drawing):
    return request.app.state.atlas.check(pid, body.model_dump())


@router.put("/atlas/{pid}")
def save(request: Request, pid: str, body: Save, user: dict = Depends(researcher)):
    return request.app.state.atlas.save(pid, body.model_dump(include={"lines", "virtual", "labels"}), body.reviewed, body.revision, user["name"])


@router.delete("/atlas/{pid}", dependencies=[Depends(researcher)])
def revert(request: Request, pid: str):
    return request.app.state.atlas.revert(pid)
