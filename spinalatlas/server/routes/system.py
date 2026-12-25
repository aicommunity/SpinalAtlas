"""Состояние системы, вычислители, журналы и вход для вычислителей других машин."""
from __future__ import annotations

import shutil
import tempfile
import time
import zipfile
from pathlib import Path

import httpx
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import FileResponse, Response, StreamingResponse
from pydantic import BaseModel, Field
from starlette.background import BackgroundTask

from ... import __version__
from ..._build import build
from ...core.paths import workspace_id
from ..access import admin, observer

router = APIRouter()


def attached(data: bytes, name: str) -> Response:
    return Response(data, media_type="text/plain; charset=utf-8", headers={"Content-Disposition": f'attachment; filename="{name}"'})


@router.get("/health")
def health(request: Request):
    st = request.app.state
    return {"service": "spinalatlas", "version": __version__, "build": build(), "mode": "server", "auth_required": st.settings.auth_required, "workspace_id": workspace_id(st.workspace), **({"training": True} if st.settings.training else {})}


@router.get("/status", dependencies=[Depends(observer)])
async def status(request: Request):
    st = request.app.state
    disk = shutil.disk_usage(st.workspace)
    out = {"version": __version__, "build": build(), "workspace": str(st.workspace), "disk_free": disk.free, "sections": len(st.sections.all()), "queue": None}
    try:
        out["queue"] = await st.queue.call("GET", "/status")
    except HTTPException as e:
        out["queue_error"] = e.detail
    return out


class TokenName(BaseModel):
    name: str = Field(..., min_length=1, max_length=80)


@router.get("/worker-tokens", dependencies=[Depends(admin)])
async def tokens(request: Request):
    return await request.app.state.queue.call("GET", "/worker-tokens")


@router.post("/worker-tokens", status_code=201)
async def new_token(request: Request, body: TokenName, user: dict = Depends(admin)):
    return await request.app.state.queue.call("POST", "/worker-tokens", {"name": body.name, "created_by": user["name"]})


@router.delete("/worker-tokens/{token_id}", dependencies=[Depends(admin)], status_code=204)
async def drop_token(request: Request, token_id: str):
    if not token_id.isalnum():
        raise HTTPException(404, "нет такого токена")
    await request.app.state.queue.call("DELETE", f"/worker-tokens/{token_id}")


@router.delete("/workers/{worker_id}", dependencies=[Depends(admin)], status_code=204)
async def forget(request: Request, worker_id: str):
    if not worker_id.isalnum():
        raise HTTPException(404, "нет такого вычислителя")
    await request.app.state.queue.call("DELETE", f"/workers/{worker_id}")


LOGS = ("supervisor", "server", "orchestrator", "worker")


@router.get("/logs", dependencies=[Depends(admin)])
def logs(request: Request):
    root = request.app.state.workspace / "state" / "logs"
    return [{"name": n, "size": (root / f"{n}.log").stat().st_size} for n in LOGS if (root / f"{n}.log").exists()]


@router.get("/logs/archive", dependencies=[Depends(admin)])
def all_logs(request: Request):
    """Все журналы программы одним архивом, вместе с прежними частями: их просят, когда что-то сломалось."""
    ws = request.app.state.workspace
    folder = ws / "state" / "uploads"
    folder.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=folder, suffix=".zip", delete=False) as t:
        with zipfile.ZipFile(t, "w", zipfile.ZIP_DEFLATED) as z:
            for n in LOGS:
                for p in sorted((ws / "state" / "logs").glob(f"{n}.*")):
                    z.writestr(p.name, p.read_bytes())  # журнал растёт, пока его читают: берётся то, что есть сейчас
    return FileResponse(t.name, filename=f"spinalatlas-logs-{time.strftime('%Y-%m-%d')}.zip", media_type="application/zip", background=BackgroundTask(Path(t.name).unlink, missing_ok=True))


@router.get("/logs/{name}/file", dependencies=[Depends(admin)])
def log_file(request: Request, name: str):
    p = request.app.state.workspace / "state" / "logs" / f"{name}.log"
    if name not in LOGS or not p.exists():
        raise HTTPException(404, "нет такого журнала")
    return attached(p.read_bytes(), f"spinalatlas-{name}.log")


@router.get("/logs/{name}", dependencies=[Depends(admin)])
def log(request: Request, name: str, tail: int = 200_000):
    if name not in LOGS:
        raise HTTPException(404, "нет такого журнала")
    p = request.app.state.workspace / "state" / "logs" / f"{name}.log"
    if not p.exists():
        raise HTTPException(404, "журнал пока пуст")
    with open(p, "rb") as f:
        f.seek(max(0, p.stat().st_size - min(tail, 2_000_000)))
        return {"name": name, "text": f.read().decode("utf-8", "replace")}


@router.api_route("/remote/worker/{path:path}", methods=["GET", "POST", "PUT"])
async def remote_worker(request: Request, path: str):
    """Вычислители других машин. Проверку токена делает оркестратор; полный токен отсюда не принимается."""
    st = request.app.state
    auth = request.headers.get("authorization", "")
    if not auth.lower().startswith("bearer saw_"):
        raise HTTPException(401, "нужен токен вычислителя")
    if ".." in path:
        raise HTTPException(400, "недопустимый адрес")
    req = st.queue.http.build_request(request.method, f"/worker/{path}", params=request.query_params, content=request.stream() if request.method != "GET" else None,
                                      headers={"authorization": auth, **({"content-type": request.headers["content-type"]} if "content-type" in request.headers else {})})
    try:
        r = await st.queue.http.send(req, stream=True)
    except httpx.TransportError as e:
        raise HTTPException(503, "оркестратор не отвечает") from e

    async def body():
        try:
            async for block in r.aiter_raw():
                yield block
        finally:
            await r.aclose()
    keep = {k: v for k, v in r.headers.items() if k.lower() in ("content-type", "content-length", "content-encoding")}
    return StreamingResponse(body(), status_code=r.status_code, headers=keep)
