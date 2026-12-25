"""Страница «Доступ из сети»: открыть или закрыть сервер для других компьютеров без консоли."""
from __future__ import annotations

import json
import os
import sys

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from ...service import settings as config
from ...service.parts import SUPERVISED
from .. import network
from ..access import LOCAL_HOSTS, admin

router = APIRouter()
TRAINING = "state/training-access.json"


class Change(BaseModel):
    open: bool
    name: str = Field("", max_length=64)
    password: str = Field("", max_length=256)


def _here(request: Request) -> bool:
    return bool(request.client) and request.client.host in (*LOCAL_HOSTS, "testclient")


@router.get("/access", dependencies=[Depends(admin)])
def state(request: Request):
    st = request.app.state
    s = st.settings
    if s.training:  # учебная копия наружу не открывается: показывается, как это выглядело бы
        on = (st.workspace / TRAINING).exists()
        return {"open": on, "port": 8420, "https": False, "urls": ["http://192.168.1.20:8420"], "firewall": network.firewall_command(8420), "windows": sys.platform == "win32", "has_admin": on, "seen": None,
                "changeable": True, "training": True}
    scheme = "https" if s.ssl_certfile else "http"
    return {"open": not s.local, "port": s.port, "https": bool(s.ssl_certfile), "urls": [f"{scheme}://{a}:{s.port}" for a in network.addresses()], "firewall": network.firewall_command(s.port),
            "windows": sys.platform == "win32", "has_admin": any(u["role"] == "admin" and not u["disabled"] for u in st.accounts.users()), "seen": st.seen, "changeable": bool(os.environ.get(SUPERVISED)) and _here(request)}


@router.put("/access", status_code=202)
def change(request: Request, body: Change, user: dict = Depends(admin)):
    st = request.app.state
    if not _here(request):
        raise HTTPException(403, "менять доступ можно только на том компьютере, где работает SpinalAtlas")
    if not os.environ.get(SUPERVISED):
        raise HTTPException(409, "сервер запущен отдельно от системы: измените host в server.yaml и перезапустите его")
    if st.settings.training:
        if body.open:
            _admin(st.accounts, body)
            (st.workspace / TRAINING).write_text("{}", encoding="utf-8")
        else:
            (st.workspace / TRAINING).unlink(missing_ok=True)
        return {"open": body.open}
    if body.open == (not st.settings.local):
        raise HTTPException(409, "доступ уже такой")
    if body.open and st.settings.auth_required is False:
        _admin(st.accounts, body)
    new = st.settings.model_copy(update={"host": "0.0.0.0" if body.open else "127.0.0.1", "auth": None})
    new.check()
    config.save(st.workspace, new)
    (st.workspace / network.RESTART).write_text(json.dumps({"by": user["name"]}), encoding="utf-8")
    return {"open": body.open}


def _admin(accounts, body: Change) -> None:
    """Без входа сеть не открывается: нужен администратор, чей пароль знает тот, кто открывает."""
    if not body.name.strip() or not body.password:
        raise HTTPException(422, "придумайте имя и пароль администратора: без входа открыть доступ нельзя")
    known = next((u for u in accounts.users() if u["name"].casefold() == body.name.strip().casefold()), None)
    if known is None:
        accounts.create(body.name.strip(), body.password, "admin", must_change=False)
        return
    who = accounts.login(body.name, body.password)
    if who is None:
        raise HTTPException(422, "такое имя уже есть, но пароль другой")
    if who["role"] != "admin":
        raise HTTPException(422, "у этого пользователя нет прав администратора")
