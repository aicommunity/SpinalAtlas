"""Подключение другого компьютера без пароля: тот просит, на обоих экранах один код, администратор разрешает."""
from __future__ import annotations

import hashlib
import hmac
import secrets
import threading
import time
from typing import Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel, Field

from ...service import discovery
from ..access import admin, observer
from ..accounts import AccountError

router = APIRouter()
LIVE_S, PER_IP, TOTAL = 300, 2, 10


class Ask(BaseModel):
    title: str = Field(..., min_length=1, max_length=80)
    secret: str = Field(..., min_length=32, max_length=128)  # знает только просящий: по нему он заберёт ответ


class Decide(BaseModel):
    """Под каким именем компьютер будет работать: user — существующее, иначе заводится новое с ролью role."""
    allow: bool
    user: Optional[str] = Field(None, max_length=64)
    name: Optional[str] = Field(None, max_length=64)
    role: Literal["observer", "researcher"] = "researcher"


class Pairing:
    """Просьбы живут пять минут и только в памяти."""

    def __init__(self, clock=time.time):
        self.rows, self.lock, self.clock = {}, threading.Lock(), clock

    def _fresh(self) -> None:
        now = self.clock()
        self.rows = {k: r for k, r in self.rows.items() if now - r["at"] < LIVE_S}

    def ask(self, title: str, secret: str, address: str) -> dict:
        with self.lock:
            self._fresh()
            waiting = [r for r in self.rows.values() if r["state"] == "waiting"]
            if len(waiting) >= TOTAL or sum(r["address"] == address for r in waiting) >= PER_IP:
                raise HTTPException(429, "слишком много просьб о подключении, подождите несколько минут")
            i, code = secrets.token_hex(8), f"{secrets.randbelow(10**6):06d}"
            self.rows[i] = {"id": i, "title": title, "address": address, "code": code, "at": self.clock(), "state": "waiting", "secret": hashlib.sha256(secret.encode()).hexdigest(), "user": None}
            return {"id": i, "code": code, "live_s": LIVE_S}

    def waiting(self) -> list[dict]:
        with self.lock:
            self._fresh()
            return [{k: r[k] for k in ("id", "title", "address", "code", "at")} for r in self.rows.values() if r["state"] == "waiting"]

    def take(self, i: str) -> dict:
        """Просьба, которую решает администратор. Вторым решением первое не изменить."""
        with self.lock:
            self._fresh()
            r = self.rows.get(i)
            if r is None or r["state"] != "waiting":
                raise HTTPException(404, "просьба устарела или уже решена")
            r["state"] = "deciding"
            return r

    def answer(self, i: str, secret: str) -> dict:
        with self.lock:
            self._fresh()
            r = self.rows.get(i)
            if r is None or not hmac.compare_digest(r["secret"], hashlib.sha256(secret.encode()).hexdigest()):
                raise HTTPException(404, "просьба устарела: попросите ещё раз")
            if r["state"] in ("allowed", "denied"):
                del self.rows[i]  # ответ отдаётся один раз
            return r


@router.get("/network/servers", dependencies=[Depends(observer)])
async def servers(request: Request):
    """Другие серверы SpinalAtlas в этой же сети."""
    from ...core.paths import workspace_id
    mine = workspace_id(request.app.state.workspace)
    return [s for s in await run_in_threadpool(discovery.find) if s["id"] != mine]


@router.post("/pairing", status_code=201)
def ask(request: Request, body: Ask):
    st = request.app.state
    if not st.settings.auth_required:
        raise HTTPException(409, "этот сервер не требует входа")
    return st.pairing.ask(body.title, body.secret, request.client.host if request.client else "?")


@router.get("/pairing", dependencies=[Depends(admin)])
def waiting(request: Request):
    return request.app.state.pairing.waiting()


@router.post("/pairing/{i}/decision", status_code=204)
def decide(request: Request, i: str, body: Decide, user: dict = Depends(admin)):
    st = request.app.state
    r = st.pairing.take(i)
    try:
        if not body.allow:
            r["state"] = "denied"
            return
        name = (body.user or body.name or "").strip()
        if body.user:
            if not any(u["name"].casefold() == name.casefold() and not u["disabled"] for u in st.accounts.users()):
                raise HTTPException(422, "нет такого пользователя")
        else:  # войти этой записью через браузер нельзя, пока администратор не задаст пароль: его никто не знает
            st.accounts.create(name, secrets.token_urlsafe(24), body.role)
        r["user"], r["state"] = name, "allowed"
    except (HTTPException, AccountError):
        r["state"] = "waiting"
        raise


@router.post("/pairing/{i}/answer")
def answer(request: Request, i: str, body: Ask):
    """Просящий узнаёт решение. Токен создаётся только сейчас и отдаётся один раз."""
    st = request.app.state
    r = st.pairing.answer(i, body.secret)
    if r["state"] == "denied":
        return {"state": "denied"}
    if r["state"] != "allowed":
        return {"state": "waiting"}
    role = next((u["role"] for u in st.accounts.users() if u["name"].casefold() == r["user"].casefold() and not u["disabled"]), None)
    if role is None:
        return {"state": "denied"}
    return {"state": "allowed", **st.accounts.create_token(r["user"], r["title"]), "user": r["user"], "role": role}
