"""Веб-интерфейс клиента: страницы и курс — с этой машины, данные — с выбранного сервера.

Браузер общается только с локальной копией, поэтому токен сервера в него не попадает.
"""
from __future__ import annotations

from contextlib import asynccontextmanager
from typing import Optional

import httpx
from fastapi import FastAPI, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel, Field

from .. import __version__
from .._build import build
from ..core.paths import learn_root
from ..learn.routes import PracticeError, make_router
from ..server import web
from . import connections

PASS_REQUEST = ("content-type", "accept", "range", "if-none-match")
PASS_RESPONSE = ("content-type", "content-length", "content-disposition", "content-range", "accept-ranges", "etag", "cache-control", "content-security-policy", "last-modified")


class NewConnection(BaseModel):
    url: str = Field(..., max_length=300)
    name: Optional[str] = Field(None, max_length=80)
    user: Optional[str] = Field(None, max_length=64)
    password: Optional[str] = Field(None, max_length=256)
    verify: bool = True


def create_app(port: int = 8430) -> FastAPI:
    @asynccontextmanager
    async def life(app: FastAPI):
        app.state.http = {}
        yield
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

    # Курс работает на этой машине и без сервера, поэтому стоит раньше пересылки
    app.include_router(make_router(app, learn_root(), learner, True, lambda: {"SPINALATLAS_URL": f"http://127.0.0.1:{port}"}), prefix="/api/v1")

    def upstream(verify: bool) -> httpx.AsyncClient:
        if verify not in app.state.http:
            app.state.http[verify] = httpx.AsyncClient(timeout=httpx.Timeout(300, connect=8), verify=verify)
        return app.state.http[verify]

    @app.api_route("/api/v1/{path:path}", methods=["GET", "POST", "PUT", "PATCH", "DELETE"])
    async def forward(request: Request, path: str):
        if path.startswith(("local/", "remote/")):
            raise HTTPException(404, "нет такого адреса")
        c = await run_in_threadpool(connections.current)
        if c is None:
            raise HTTPException(409, "сервер не выбран: добавьте подключение")
        headers = {k: request.headers[k] for k in PASS_REQUEST if k in request.headers}
        if c["token"]:
            headers["authorization"] = f"Bearer {c['token']}"
        http = upstream(c["verify"])
        # Адрес собирается заново, чтобы имя пути не могло увести запрос на другой сервер
        url = httpx.URL(c["url"]).copy_with(raw_path=request.scope["raw_path"] + (b"?" + request.scope["query_string"] if request.scope["query_string"] else b""))
        req = http.build_request(request.method, url, headers=headers, content=request.stream() if request.method in ("POST", "PUT", "PATCH") else None)
        try:
            r = await http.send(req, stream=True)
        except httpx.TransportError as e:
            raise HTTPException(502, f"сервер {c['name']} не отвечает") from e

        async def body():
            try:
                async for block in r.aiter_raw():
                    yield block
            finally:
                await r.aclose()
        keep = {k: r.headers[k] for k in (*PASS_RESPONSE, "content-encoding") if k in r.headers}
        return StreamingResponse(body(), status_code=r.status_code, headers=keep)

    web.pages(app)
    return app
