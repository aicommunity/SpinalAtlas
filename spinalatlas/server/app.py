"""Сборка сервера управления."""
from __future__ import annotations

import asyncio
import json
import logging
import socket
import time
from contextlib import asynccontextmanager
from pathlib import Path

import httpx
from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse
from starlette.middleware.sessions import SessionMiddleware

from .. import __version__
from .._build import build
from ..core.paths import init_workspace, learn_root, workspace_id
from ..core.section_edit import NoBorders
from ..learn.routes import PracticeError, make_router
from ..orchestrator.secrets import internal_token
from ..orchestrator.store import QueueError
from ..service import discovery
from ..service.settings import Settings
from . import help, network, web
from .access import LOCAL_HOSTS, client_ip, is_local_client, observer
from .accounts import AccountError, Accounts, Throttle
from .atlas_edit import AtlasEdits, EditError
from .projects import Projects
from .results import Results
from .routes import access, archive, atlas, auth, jobs, pairing, projects, sections, series, sources, system, trash
from .sections import SectionError, Sections
from .sources import Sources
from .tiles import Tiles
from .transfer import Transfer

log = logging.getLogger("spinalatlas.server")


class QueueClient:
    """Обращения к оркестратору от имени сервера."""

    def __init__(self, port: int, token: str):
        self.http = httpx.AsyncClient(base_url=f"http://127.0.0.1:{port}", timeout=httpx.Timeout(60, connect=3), limits=httpx.Limits(max_connections=200))
        self.auth = {"authorization": f"Bearer {token}"}

    async def call(self, method: str, path: str, body=None, params=None):
        try:
            r = await self.http.request(method, path, json=body, params=params, headers=self.auth)
        except httpx.TransportError as e:
            raise HTTPException(503, "оркестратор не отвечает: очередь задач временно недоступна") from e
        if r.status_code >= 400:
            try:
                detail = r.json()["detail"]
            except (ValueError, KeyError):
                detail = "ошибка оркестратора"
            raise HTTPException(r.status_code, detail)
        return r.json() if r.content else None


def create_app(workspace: Path, settings: Settings) -> FastAPI:
    settings.check()
    init_workspace(workspace)
    token = internal_token(workspace)

    @asynccontextmanager
    async def life(app: FastAPI):
        beacon = None
        if not settings.local and settings.discoverable and not settings.training:
            try:
                beacon = discovery.Beacon(lambda: {"service": "spinalatlas", "id": workspace_id(st.workspace), "name": socket.gethostname(), "port": settings.port, "scheme": "https" if settings.ssl_certfile else "http", "version": __version__, "build": build()})
            except OSError as e:
                log.warning("другие компьютеры не найдут этот сервер сами: порт UDP %s занят (%s)", discovery.PORT, e)
        yield
        if beacon:
            await run_in_threadpool(beacon.close)
        if hasattr(app.state, "sandboxes"):
            await run_in_threadpool(app.state.sandboxes.close)
        if hasattr(app.state, "learn_http"):
            await app.state.learn_http.aclose()
        await app.state.queue.http.aclose()
        app.state.accounts.close()

    app = FastAPI(title="SpinalAtlas", version=__version__, lifespan=life, docs_url=None, redoc_url=None, openapi_url=None)
    st = app.state
    st.workspace, st.settings, st.internal = Path(workspace), settings, token
    st.accounts, st.throttle, st.ip_throttle, st.pairing = Accounts(workspace / "state"), Throttle(), Throttle(limit=50), pairing.Pairing()
    st.conclusion_lock = asyncio.Lock()
    st.sections, st.atlas, st.queue = Sections(workspace), AtlasEdits(workspace), QueueClient(settings.orchestrator_port, token)
    st.tiles = Tiles(st.sections)
    st.projects, st.seen = Projects(Path(workspace), st.sections), None  # seen — последнее обращение с другого компьютера
    st.results = Results(Path(workspace), st.sections, st.projects)
    st.sources = Sources(Path(workspace))
    st.transfer = Transfer(st)
    app.middleware("http")(st.transfer.guard)
    if settings.auth_required and (note := st.accounts.bootstrap()):
        log.warning("создан администратор, пароль для первого входа — в файле %s", note)

    web.guard(app, lambda: settings.local)

    @app.get("/api/v1/openapi.json", dependencies=[Depends(observer)], include_in_schema=False)
    def openapi_schema():
        return app.openapi()

    @app.middleware("http")
    async def notice_others(request: Request, call_next):
        ip = client_ip(request)
        local_direct = is_local_client(request)
        r = await call_next(request)
        if local_direct or ip in (*LOCAL_HOSTS, "testclient", "", "?") or r.status_code >= 400:
            return r
        if (st.seen or {}).get("address") == ip or not network.own(ip):  # свой же сетевой адрес не в счёт
            st.seen = {"address": ip, "at": time.time()}
        return r
    secret = json.loads((workspace / "state" / "secrets.json").read_text(encoding="utf-8"))["session"]
    app.add_middleware(SessionMiddleware, secret_key=secret, session_cookie=f"spinalatlas_{settings.port}", max_age=14 * 86400, same_site="lax", https_only=bool(settings.ssl_certfile))

    for kind in (SectionError, EditError, QueueError, PracticeError):
        app.add_exception_handler(kind, _known)
    app.add_exception_handler(NoBorders, lambda _, e: JSONResponse({"detail": str(e)}, status_code=409))
    app.add_exception_handler(AccountError, lambda _, e: JSONResponse({"detail": str(e)}, status_code=422))
    app.include_router(help.router, prefix="/api/v1")
    for part in (auth, pairing, archive, projects, series, sections, jobs, atlas, sources, access, system, trash):
        app.include_router(part.router, prefix="/api/v1")
    if settings.training:  # в учебной копии курса нет: он работает снаружи, и программы учеников здесь не запускаются
        web.pages(app)
        return app
    # Программы учеников запускаются, только если сервер открыт на этой же машине и им пользуется её хозяин
    here = settings.local and not settings.auth_required
    root = learn_root() if here else workspace / "state" / "learn"
    app.include_router(make_router(app, root, observer, here, lambda: {"SPINALATLAS_URL": settings.url, "SPINALATLAS_TOKEN": token}), prefix="/api/v1")
    web.pages(app)
    return app


def _known(_: Request, e) -> JSONResponse:
    return JSONResponse({"detail": str(e)}, status_code=e.status)
