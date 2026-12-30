"""Веб-интерфейс клиента: страницы и курс — с этой машины, данные — с выбранного сервера.

Браузер общается только с локальной копией, поэтому токен сервера в него не попадает.
"""
from __future__ import annotations

from contextlib import asynccontextmanager
from typing import Optional

import httpx
from fastapi import FastAPI, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from .. import __version__
from .._build import build
from ..core.paths import learn_root
from ..learn.routes import PracticeError, make_router
from ..server import help, web
from ..server.relay import relay
from ..service import discovery
from . import connections


class NewConnection(BaseModel):
    url: str = Field(..., max_length=300)
    name: Optional[str] = Field(None, max_length=80)
    user: Optional[str] = Field(None, max_length=64)
    password: Optional[str] = Field(None, max_length=256)
    verify: bool = True


class Wanted(BaseModel):
    url: str = Field(..., max_length=300)
    name: Optional[str] = Field(None, max_length=80)
    verify: bool = True


def create_app(port: int = 8430) -> FastAPI:
    @asynccontextmanager
    async def life(app: FastAPI):
        app.state.http, app.state.asked = {}, {}
        yield
        await run_in_threadpool(app.state.sandboxes.close)
        if hasattr(app.state, "learn_http"):
            await app.state.learn_http.aclose()
        for c in app.state.http.values():
            await c.aclose()

    app = FastAPI(title="SpinalAtlas: клиент", version=__version__, lifespan=life, docs_url=None, redoc_url=None, openapi_url=None)
    web.guard(app, lambda: True)

    @app.exception_handler(connections.ConnectError)
    async def bad(_, e):
        return JSONResponse({"detail": str(e)}, status_code=422)

    @app.get("/api/v1/health")
    def health():
        c = connections.current()
        return {"service": "spinalatlas", "version": __version__, "build": build(), "mode": "client", "auth_required": False, "server": c and connections.public(c)}

    @app.get("/api/v1/local/connections")
    def all_connections():
        d = connections.load()
        return {"current": d["current"], "servers": [connections.public(s) for s in d["servers"]]}

    @app.post("/api/v1/local/connections", status_code=201)
    def add(body: NewConnection):
        return connections.add(body.url, body.name, body.user, body.password, body.verify)

    @app.get("/api/v1/local/discover")
    def discover():
        """Серверы в этой сети. Уже подключённые отмечены."""
        known = {s["url"] for s in connections.load()["servers"]}
        return [{**s, "known": s["url"] in known} for s in discovery.find()]

    @app.post("/api/v1/local/pairing", status_code=201)
    def ask(body: Wanted):
        d = connections.ask(body.url, body.name, body.verify)
        if mine := d.pop("_", None):
            app.state.asked = dict(list({**app.state.asked, d["id"]: mine}.items())[-10:])
        return d

    @app.get("/api/v1/local/pairing/{i}")
    def answered(i: str):
        if i not in app.state.asked:
            raise HTTPException(404, "просьба устарела: попросите ещё раз")
        d = connections.answer(i, app.state.asked[i])
        if d["state"] != "waiting":
            app.state.asked.pop(i, None)
        return d

    @app.post("/api/v1/local/connections/{name}/select", status_code=204)
    def choose(name: str):
        connections.select(name)

    @app.delete("/api/v1/local/connections/{name}", status_code=204)
    def remove(name: str):
        connections.remove(name)

    @app.exception_handler(PracticeError)
    async def practice_error(_, e):
        return JSONResponse({"detail": str(e)}, status_code=e.status)

    def learner() -> dict:
        """Успехи не зависят от выбранного сервера; имя на нём нужно, чтобы проверка узнавала правки ученика."""
        c = connections.current()
        return {"name": "локально", "server_name": (c and c["user"]) or "локально"}

    app.include_router(help.router, prefix="/api/v1")
    # Курс работает на этой машине и без сервера, поэтому стоит раньше пересылки
    app.include_router(make_router(app, learn_root(), learner, True, lambda: {"SPINALATLAS_URL": f"http://127.0.0.1:{port}"}), prefix="/api/v1")

    def upstream(verify: bool) -> httpx.AsyncClient:
        if verify not in app.state.http:
            # Большие архивы и снимки передаются потоково и могут идти дольше 5 минут.
            app.state.http[verify] = httpx.AsyncClient(timeout=httpx.Timeout(None, connect=8, pool=30), verify=verify)
        return app.state.http[verify]

    @app.api_route("/api/v1/{path:path}", methods=["GET", "POST", "PUT", "PATCH", "DELETE"])
    async def forward(request: Request, path: str):
        if path.startswith(("local/", "remote/")):
            raise HTTPException(404, "нет такого адреса")
        c = await run_in_threadpool(connections.current)
        if c is None:
            raise HTTPException(409, "сервер не выбран: добавьте подключение")
        try:
            return await relay(upstream(c["verify"]), request, c["url"], token=c["token"])
        except httpx.TransportError as e:
            raise HTTPException(502, f"сервер {c['name']} не отвечает") from e

    web.pages(app)
    return app
