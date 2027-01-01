"""HTTP-интерфейс оркестратора. Слушает только 127.0.0.1; наружу его команды выходят через сервер управления."""
from __future__ import annotations

import asyncio
import hashlib
import hmac
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, Optional

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, Field

from .. import __version__, tasks
from ..core.paths import workspace_id
from . import secrets as tok
from .store import Queue, QueueError, inside

SWEEP_S = 2.0
PROTOCOL = 2  # меняется, когда старый вычислитель не сможет работать с новым оркестратором
MAX_LOG_CHUNK = 4 << 20
MAX_OUTPUT_BYTES = 2 << 30
MAX_HASH_CACHE = 4096


class Item(BaseModel):
    type: str
    params: dict[str, Any] = Field(default_factory=dict)
    title: Optional[str] = None
    priority: int = Field(0, ge=-10, le=10)
    section: Optional[str] = None
    after: list[int] = Field(default_factory=list)
    depends_on: list[str] = Field(default_factory=list)
    extra: dict[str, Any] = Field(default_factory=dict)


class Submit(BaseModel):
    items: list[Item] = Field(..., min_length=1, max_length=50)
    created_by: str = "локально"


class Register(BaseModel):
    worker_id: str = Field(..., pattern=r"^[A-Za-z0-9_-]{8,64}$")
    name: str
    host: str
    caps: list[str]
    info: dict[str, Any] = Field(default_factory=dict)
    remote: bool = False
    protocol: int = PROTOCOL
    fresh: bool = False


class Lease(BaseModel):
    worker_id: str
    caps: list[str]
    only: Optional[list[str]] = None
    wait_s: float = Field(0, ge=0, le=25)


class Beat(BaseModel):
    progress: Optional[float] = Field(None, ge=0, le=1)
    stage: Optional[str] = None


class Finish(BaseModel):
    ok: bool
    result: Optional[dict[str, Any]] = None
    error: Optional[str] = None
    exit_code: Optional[int] = None
    retry: bool = False


def create_app(workspace: Path) -> FastAPI:
    q = Queue(workspace)
    internal = tok.internal_token(workspace)
    hashes: dict[tuple, str] = {}

    @asynccontextmanager
    async def life(app: FastAPI):
        async def sweeper():
            while True:
                await asyncio.sleep(SWEEP_S)
                await run_in_threadpool(q.sweep)
        t = asyncio.create_task(sweeper())
        yield
        t.cancel()
        q.close()

    app = FastAPI(title="SpinalAtlas: оркестратор", version=__version__, lifespan=life, docs_url=None, redoc_url=None, openapi_url=None)
    app.state.queue = q

    @app.exception_handler(QueueError)
    async def queue_error(_, e: QueueError):
        return JSONResponse({"detail": str(e)}, status_code=e.status)

    def bearer(request: Request) -> str:
        kind, _, token = request.headers.get("authorization", "").partition(" ")
        if kind.lower() != "bearer" or not token:
            raise HTTPException(401, "нужен токен")
        return token

    def full(request: Request) -> None:
        if not hmac.compare_digest(bearer(request), internal):
            raise HTTPException(403, "недостаточно прав")

    def worker(request: Request) -> str | None:
        """None — вычислитель этой машины, иначе номер выданного токена."""
        token = bearer(request)
        if hmac.compare_digest(token, internal):
            return None
        tid = tok.check_worker_token(q, token)
        if tid is None:
            raise HTTPException(401, "токен вычислителя не подходит или отозван")
        return tid

    def digest(p: Path) -> str:
        s = p.stat()
        key = (str(p), s.st_mtime_ns, s.st_size)
        if key not in hashes:
            if len(hashes) >= MAX_HASH_CACHE:
                hashes.clear()
            h = hashlib.sha256()
            with open(p, "rb") as f:
                while block := f.read(1 << 20):
                    h.update(block)
            hashes[key] = h.hexdigest()
        return hashes[key]

    @app.get("/health")
    def health():
        return {"service": "spinalatlas-orchestrator", "version": __version__, "protocol": PROTOCOL, "workspace_id": workspace_id(workspace)}

    @app.get("/status", dependencies=[Depends(full)])
    def status():
        return {"version": __version__, "counts": q.counts(), "workers": q.workers()}

    @app.get("/tasks", dependencies=[Depends(full)])
    def task_types():
        return [tasks.schema(t) for t in tasks.all_tasks().values()]

    @app.get("/sections", dependencies=[Depends(full)])
    def by_section():
        return q.by_section()

    @app.get("/jobs", dependencies=[Depends(full)])
    def jobs(state: Optional[str] = None, section: Optional[str] = None, group: Optional[str] = None, type: Optional[str] = None,
             limit: int = 100, before: Optional[int] = None):
        return q.jobs(state.split(",") if state else None, section, group, type, limit, before)

    @app.post("/jobs", dependencies=[Depends(full)], status_code=201)
    def submit(body: Submit):
        return q.submit([i.model_dump() for i in body.items], body.created_by)

    @app.post("/jobs/adopt", dependencies=[Depends(full)], status_code=201)
    def adopt(body: dict[str, Any]):
        return q.adopt(body.get("jobs") or [], body.get("operation"))

    @app.post("/imports/{operation}/resolve", dependencies=[Depends(full)])
    def resolve_import(operation: str):
        return q.resolve_import(operation)

    @app.get("/jobs/{job_id}", dependencies=[Depends(full)])
    def job(job_id: str):
        return q.job(job_id)

    @app.post("/jobs/{job_id}/cancel", dependencies=[Depends(full)])
    def cancel(job_id: str):
        return q.cancel(job_id)

    @app.post("/jobs/{job_id}/retry", dependencies=[Depends(full)])
    def retry(job_id: str):
        return q.retry(job_id)

    @app.delete("/jobs/{job_id}", dependencies=[Depends(full)], status_code=204)
    def delete(job_id: str):
        q.delete(job_id)

    @app.get("/jobs/{job_id}/log", dependencies=[Depends(full)])
    def log(job_id: str, attempt: Optional[int] = None, offset: int = 0):
        return q.read_log(job_id, attempt, max(0, offset))

    @app.get("/worker-tokens", dependencies=[Depends(full)])
    def tokens():
        return tok.worker_tokens(q)

    @app.post("/worker-tokens", dependencies=[Depends(full)], status_code=201)
    def new_token(body: dict[str, str]):
        return tok.create_worker_token(q, body.get("name") or "вычислитель", body.get("created_by") or "локально")

    @app.delete("/worker-tokens/{token_id}", dependencies=[Depends(full)], status_code=204)
    def drop_token(token_id: str):
        tok.revoke_worker_token(q, token_id)

    @app.delete("/workers/{worker_id}", dependencies=[Depends(full)], status_code=204)
    def forget(worker_id: str):
        q.forget_worker(worker_id)

    # --- вычислители ---
    @app.post("/worker/register")
    def register(body: Register, token_id: Optional[str] = Depends(worker)):
        if body.protocol != PROTOCOL:
            raise HTTPException(426, f"версии не совпадают: у оркестратора {__version__}, обновите вычислитель")
        # Вычислитель с выданным токеном считается удалённым, что бы он о себе ни сообщил
        q.register_worker(body.worker_id, body.name, body.host, body.caps, body.info, body.remote or token_id is not None, token_id, body.fresh)
        return {"version": __version__, "workspace_id": workspace_id(workspace)}

    def own(worker_id: str, token_id: str | None) -> None:
        w = next((w for w in q.workers() if w["id"] == worker_id), None)
        if w is None:
            raise HTTPException(404, "вычислитель не зарегистрирован")
        if token_id is not None and w["token_id"] != token_id:
            raise HTTPException(403, "это другой вычислитель")

    @app.post("/worker/lease")
    async def lease(body: Lease, token_id: Optional[str] = Depends(worker)):
        await run_in_threadpool(own, body.worker_id, token_id)
        end = asyncio.get_running_loop().time() + body.wait_s
        while True:
            got = await run_in_threadpool(q.lease, body.worker_id, body.caps, body.only)
            if got or asyncio.get_running_loop().time() >= end:
                return got or {}
            await asyncio.sleep(0.5)

    def own_lease(lease_id: str, token_id: str | None) -> None:
        if token_id is not None and q.lease_owner(lease_id) != token_id:
            raise HTTPException(403, "эта аренда принадлежит другому вычислителю")

    @app.get("/worker/leases/{lease_id}/inputs")
    def inputs(lease_id: str, token_id: Optional[str] = Depends(worker)):
        own_lease(lease_id, token_id)
        out = []
        for rel in q.input_files(lease_id):
            p = inside(q.ws, rel)
            if not p.is_file():
                raise HTTPException(404, f"нет файла {rel}")
            out.append({"path": rel, "size": p.stat().st_size, "sha256": digest(p)})
        return out

    @app.get("/worker/leases/{lease_id}/input")
    def input_file(lease_id: str, path: str, token_id: Optional[str] = Depends(worker)):
        own_lease(lease_id, token_id)
        if path not in q.input_files(lease_id):  # вычислителю доступны только файлы его задачи
            raise HTTPException(403, "этот файл не нужен задаче")
        return FileResponse(inside(q.ws, path))

    @app.post("/worker/leases/{lease_id}/heartbeat")
    def heartbeat(lease_id: str, body: Beat, token_id: Optional[str] = Depends(worker)):
        own_lease(lease_id, token_id)
        return q.heartbeat(lease_id, body.progress, body.stage)

    @app.post("/worker/leases/{lease_id}/log")
    async def write_log(lease_id: str, offset: int, request: Request, token_id: Optional[str] = Depends(worker)):
        await run_in_threadpool(own_lease, lease_id, token_id)
        chunks, size = [], 0
        async for block in request.stream():
            size += len(block)
            if size > MAX_LOG_CHUNK:
                raise HTTPException(413, "кусок журнала превышает допустимый размер")
            chunks.append(block)
        return {"offset": await run_in_threadpool(q.write_log, lease_id, offset, b"".join(chunks))}

    @app.put("/worker/leases/{lease_id}/output")
    async def output(lease_id: str, path: str, sha256: str, request: Request, token_id: Optional[str] = Depends(worker)):
        await run_in_threadpool(own_lease, lease_id, token_id)
        p = await run_in_threadpool(q.out_path, lease_id, path)
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp, h, written = p.with_name(p.name + ".part"), hashlib.sha256(), 0
        try:
            with open(tmp, "wb") as f:
                async for block in request.stream():
                    written += len(block)
                    if written > MAX_OUTPUT_BYTES:
                        raise HTTPException(413, "файл результата превышает допустимый размер")
                    h.update(block)
                    await run_in_threadpool(f.write, block)
            if h.hexdigest() != sha256:
                raise HTTPException(400, "файл пришёл повреждённым")
            tmp.replace(p)
        except BaseException:
            tmp.unlink(missing_ok=True)
            raise
        return {"size": p.stat().st_size}

    @app.post("/worker/leases/{lease_id}/finish")
    def finish(lease_id: str, body: Finish, token_id: Optional[str] = Depends(worker)):
        own_lease(lease_id, token_id)
        return {"state": q.finish(lease_id, body.ok, body.result, body.error, body.exit_code, body.retry)["state"]}

    @app.post("/worker/leases/{lease_id}/release", status_code=204)
    def release(lease_id: str, token_id: Optional[str] = Depends(worker)):
        own_lease(lease_id, token_id)
        q.give_back(lease_id)

    return app
