"""Корзина: удалённые срезы и проекты, их возвращение и окончательная очистка по запросу пользователя."""
from __future__ import annotations

from fastapi import APIRouter, Depends, Request

from ..access import observer, researcher

router = APIRouter()


@router.get("/trash", dependencies=[Depends(observer)])
def trash(request: Request):
    return request.app.state.projects.trash()


@router.post("/trash/{item}/restore")
def restore(request: Request, item: str, user: dict = Depends(researcher)):
    return request.app.state.projects.restore(item, user["name"])


@router.delete("/trash/{item}", dependencies=[Depends(researcher)])
def purge_one(request: Request, item: str):
    return request.app.state.projects.purge(item)


@router.delete("/trash", dependencies=[Depends(researcher)])
def purge_all(request: Request):
    return request.app.state.projects.purge_all()
