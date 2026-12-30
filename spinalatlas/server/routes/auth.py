"""Вход, пароль, токены клиентов, пользователи."""
from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from ..access import admin, client_ip, identify, observer
from ..accounts import ROLES

router = APIRouter()


class Login(BaseModel):
    name: str = Field(..., max_length=64)
    password: str = Field(..., max_length=256)
    title: str = Field("клиент", max_length=80)


class Password(BaseModel):
    old: str = Field(..., max_length=256)
    new: str = Field(..., max_length=256)


class NewUser(BaseModel):
    name: str
    password: str = Field(..., max_length=256)
    role: str = "observer"


class UserPatch(BaseModel):
    role: Optional[str] = None
    disabled: Optional[bool] = None
    password: Optional[str] = Field(None, max_length=256)


def _login(request: Request, body: Login) -> dict:
    st, ip = request.app.state, client_ip(request)
    user_key = f"{ip}|{body.name.strip().casefold()}"
    if st.throttle.blocked(user_key) or st.ip_throttle.blocked(ip):
        raise HTTPException(429, "слишком много неудачных попыток, подождите 5 минут")
    user = st.accounts.login(body.name, body.password)
    if user is None:
        st.throttle.fail(user_key)
        st.ip_throttle.fail(ip)
        raise HTTPException(401, "неверное имя или пароль")
    st.throttle.ok(user_key)
    return user


@router.get("/auth/me")
def me(request: Request):
    user = identify(request)
    return {"auth_required": request.app.state.settings.auth_required, "user": user and {k: user[k] for k in ("name", "role", "must_change")}, "roles": ROLES}


@router.post("/auth/login")
def login(request: Request, body: Login):
    user = _login(request, body)
    request.session.clear()
    request.session["user"] = {"name": user["name"], "version": user["version"]}
    return {k: user[k] for k in ("name", "role", "must_change")}


@router.post("/auth/logout", status_code=204)
def logout(request: Request):
    request.session.clear()


@router.post("/auth/password", status_code=204)
def password(request: Request, body: Password):
    user = identify(request)
    if user is None or user["name"] == "локально":
        raise HTTPException(401, "нужен вход")
    version = request.app.state.accounts.change_password(user["name"], body.old, body.new)
    request.session["user"] = {"name": user["name"], "version": version}


@router.post("/auth/token", status_code=201)
def token(request: Request, body: Login):
    """Токен для другой копии SpinalAtlas: пароль на той машине не хранится."""
    user = _login(request, body)
    if user["must_change"]:
        raise HTTPException(403, "сначала войдите через браузер и смените пароль")
    return {**request.app.state.accounts.create_token(user["name"], body.title), "user": user["name"], "role": user["role"]}


@router.get("/auth/tokens")
def tokens(request: Request, user: dict = Depends(observer)):
    return request.app.state.accounts.tokens(user["name"])


@router.delete("/auth/tokens/{token_id}", status_code=204)
def drop_token(request: Request, token_id: str, user: dict = Depends(observer)):
    request.app.state.accounts.delete_token(user["name"], token_id)


@router.get("/users", dependencies=[Depends(admin)])
def users(request: Request):
    return request.app.state.accounts.users()


@router.post("/users", dependencies=[Depends(admin)], status_code=201)
def add_user(request: Request, body: NewUser):
    return request.app.state.accounts.create(body.name, body.password, body.role)


@router.patch("/users/{name}", dependencies=[Depends(admin)])
def edit_user(request: Request, name: str, body: UserPatch):
    return request.app.state.accounts.update(name, body.role, body.disabled, body.password)


@router.delete("/users/{name}", dependencies=[Depends(admin)], status_code=204)
def delete_user(request: Request, name: str):
    request.app.state.accounts.delete(name)
