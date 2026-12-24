"""Кто обращается и что ему можно."""
from __future__ import annotations

import hmac
from urllib.parse import urlsplit

from fastapi import HTTPException, Request

from .accounts import RANK

LOCAL_USER = {"name": "локально", "role": "admin", "must_change": False}
SAFE = {"GET", "HEAD", "OPTIONS"}
LOCAL_HOSTS = {"127.0.0.1", "localhost", "::1"}


def foreign_origin(request: Request) -> bool:
    """Изменяющий запрос пришёл с чужой страницы. Программы без заголовка Origin браузером не являются."""
    if request.method in SAFE:
        return False
    raw = request.headers.get("origin") or request.headers.get("referer") or ""
    if not raw:
        return False
    return urlsplit(raw).netloc.lower() != request.headers.get("host", "").lower()


def host_name(request: Request) -> str:
    return (urlsplit(f"//{request.headers.get('host', '')}").hostname or "").lower()


def identify(request: Request) -> dict | None:
    """Пользователь из токена или cookie. В локальном режиме вход не нужен."""
    st = request.app.state
    kind, _, token = request.headers.get("authorization", "").partition(" ")
    if kind.lower() == "bearer" and token:
        if hmac.compare_digest(token, st.internal):  # консоль на этой же машине
            return LOCAL_USER
        user = st.accounts.by_token(token)
        return {**user, "token": True} if user else None
    if not st.settings.auth_required:
        return LOCAL_USER
    s = request.session.get("user")
    return st.accounts.session(s["name"], s["version"]) if isinstance(s, dict) else None


def need(role: str):
    """Зависимость: требует роль не ниже указанной."""
    def check(request: Request) -> dict:
        user = identify(request)
        if user is None:
            raise HTTPException(401, "нужен вход")
        if user["must_change"] and not user.get("token"):
            raise HTTPException(403, "сначала смените пароль")
        if RANK[user["role"]] < RANK[role]:
            raise HTTPException(403, "недостаточно прав")
        return user
    return check


observer, researcher, admin = need("observer"), need("researcher"), need("admin")
