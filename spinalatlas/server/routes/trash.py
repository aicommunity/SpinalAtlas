"""Корзина: удалённые срезы и проекты, их возвращение. Окончательно программа сама ничего не удаляет."""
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
