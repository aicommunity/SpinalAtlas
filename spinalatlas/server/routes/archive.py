"""Выгрузка проектов и правок атласа одним архивом, а также обычная и возобновляемая фоновая загрузка."""
from __future__ import annotations

import asyncio
import json
import re
import shutil
import tempfile
import threading
import time
import uuid
from pathlib import Path
from typing import Literal, Optional

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from starlette.background import BackgroundTask

from ...core import summary
from .. import archive
from ..access import observer, researcher
from ..archive_choices import MAX_CHOICES
from ..atlas_edit import EditError
from ..sections import SectionError, write_json
from .series import _accepted

router = APIRouter()
STAGING_TTL_S = 1800  # временная копия архива после preview / чанков хранится 30 минут
UPLOAD_CHUNK_SIZE = 8 << 20  # 8 МиБ
MAX_CHUNK_SIZE = 16 << 20  # 16 МиБ
TASK_TTL_S = 1800


class UploadStart(BaseModel):
    filename: str = Field(..., min_length=1, max_length=260)
    size: int = Field(..., ge=1)
    fingerprint: str = Field("", max_length=200)


class RunUploadBody(BaseModel):
    preview: bool = True
    mode: Literal["merge", "copy"] = "merge"
    copy_name: Optional[str] = Field(None, max_length=120)
    resolutions: dict[str, Literal["current", "incoming"]] = Field(default_factory=dict)
    inspect: Optional[str] = Field(None, pattern=r"^[a-f0-9]{64}$")


def _staged_dir(ws: Path, *, create: bool = False) -> Path:
    d = ws / "state" / "staged"
    if create:
        d.mkdir(parents=True, exist_ok=True)
    return d


def _cleanup_staged(ws: Path, now: float | None = None) -> None:
    now = time.time() if now is None else now
    root = _staged_dir(ws)
    if not root.is_dir():
        return
    for meta in root.glob("*.json"):
        try:
            info = json.loads(meta.read_text(encoding="utf-8"))
            stamp = float(info.get("updated_at") or info.get("created_at") or 0)
            expired = now - stamp > STAGING_TTL_S
        except (OSError, ValueError, TypeError):
            expired = True
        if expired:
            stem = meta.stem
            meta.unlink(missing_ok=True)
            (root / f"{stem}.zip").unlink(missing_ok=True)
            (root / f"{stem}.part").unlink(missing_ok=True)
            shutil.rmtree(root / f"{stem}.unpacked", ignore_errors=True)
    for z in (*root.glob("*.zip"), *root.glob("*.part")):
        if not z.with_suffix(".json").is_file():
            try:
                if now - z.stat().st_mtime > STAGING_TTL_S:
                    z.unlink(missing_ok=True)
            except OSError:
                pass


def _resolve_staged(ws: Path, staging_id: str, username: str) -> tuple[Path, Path]:
    if not re.fullmatch(r"[a-f0-9]{32}", staging_id):
        raise HTTPException(422, "недопустимый идентификатор временной копии архива")
    _cleanup_staged(ws)
    root = _staged_dir(ws)
    z, meta = root / f"{staging_id}.zip", root / f"{staging_id}.json"
    if not z.is_file():
        z = root / f"{staging_id}.part"
    if not z.is_file() or not meta.is_file():
        raise HTTPException(404, "временная копия архива устарела, выберите файл заново")
    try:
        info = json.loads(meta.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise HTTPException(404, "временная копия архива устарела, выберите файл заново") from exc
    if info.get("user") != username:
        raise HTTPException(403, "эта временная копия архива принадлежит другому пользователю")
    return z, meta


def _tasks_dir(ws: Path, *, create: bool = False) -> Path:
    d = _staged_dir(ws, create=create) / "tasks"
    if create:
        d.mkdir(parents=True, exist_ok=True)
    return d


def _upload_lock(st, upload_id: str) -> threading.Lock:
    if not hasattr(st, "upload_locks_guard"):
        st.upload_locks_guard = threading.Lock()
        st.upload_locks = {}
    with st.upload_locks_guard:
        if len(st.upload_locks) > 256:
            idle = [k for k, lk in st.upload_locks.items() if k != upload_id and not lk.locked()]
            for k in idle[:len(idle) // 2 + 1]:
                st.upload_locks.pop(k, None)
        lock = st.upload_locks.get(upload_id)
        if lock is None:
            lock = threading.Lock()
            st.upload_locks[upload_id] = lock
        return lock


def _save_task(ws: Path, task: dict) -> None:
    try:
        write_json(_tasks_dir(ws, create=True) / f"{task['task_id']}.json", task)
    except OSError:
        pass


def _tasks(st) -> dict[str, dict]:
    tdir = _tasks_dir(st.workspace)
    if not hasattr(st, "archive_tasks"):
        st.archive_tasks = {}
        if tdir.is_dir():
            now = time.time()
            for p in tdir.glob("*.json"):
                try:
                    t = json.loads(p.read_text(encoding="utf-8"))
                    tid = t.get("task_id")
                    if not isinstance(tid, str):
                        continue
                    if t.get("state") == "running":
                        t["state"] = "failed"
                        t["stage"] = "failed"
                        t["status_code"] = 500
                        t["error"] = "сервер был перезапущен во время обработки архива — повторите запуск"
                        t["updated_at"] = now
                        write_json(p, t)
                    if now - float(t.get("updated_at") or 0) <= TASK_TTL_S:
                        st.archive_tasks[tid] = t
                    else:
                        p.unlink(missing_ok=True)
                except (OSError, ValueError, TypeError):
                    p.unlink(missing_ok=True)
    now = time.time()
    stale = [k for k, v in st.archive_tasks.items() if v["state"] in ("done", "failed") and now - v["updated_at"] > TASK_TTL_S]
    for k in stale:
        st.archive_tasks.pop(k, None)
        (tdir / f"{k}.json").unlink(missing_ok=True)
    return st.archive_tasks


def _task_view(t: dict) -> dict:
    return {k: v for k, v in t.items() if k != "user"}


def _validate_choices(choices: dict) -> None:
    if not isinstance(choices, dict) or len(choices) > MAX_CHOICES or any(not re.fullmatch(r"[a-f0-9]{64}", k) or v not in ("current", "incoming") for k, v in choices.items()):
        raise HTTPException(422, "укажите для каждой развилки current или incoming")


async def _history(st, section: dict, all_runs: bool) -> list[dict]:
    jobs, query = [], {"section": section["id"], "state": "done", "limit": 500}
    while True:
        page = await st.queue.call("GET", "/jobs", params=query)
        if page and "before" in query and page[0]["seq"] >= query["before"]:
            raise HTTPException(409, "история расчётов изменилась во время переноса, повторите выгрузку")
        jobs.extend(j for j in page if j["type"].startswith(archive.TYPES))
        if len(page) < query["limit"]:
            break
        query["before"] = page[-1]["seq"]
    accepted = {section["conclusion"]["job"]} if section["conclusion"] else set()
    return archive.needed(jobs, accepted, all_runs=all_runs)


@router.get("/archive")
async def export(request: Request, project: list[str] = Query([], max_length=500), atlas: bool = False, runs: Literal["last", "all"] = "last", about: str = Query("", max_length=2000), user: dict = Depends(observer)):
    """Снимки, разметка с историей, расчёты и порядок серии. runs=last — принятые и последние расчёты, all — все."""
    st = request.app.state
    projects = [st.projects.get(p) for p in dict.fromkeys(project)]
    if not projects and not atlas:
        raise HTTPException(422, "выберите проект или правки атласа")
    jobs = []
    for p in projects:
        for s in st.sections.by_project(p["id"]):
            jobs += await _history(st, s, runs == "all")

    def make() -> Path:
        folder = st.workspace / "state" / "uploads"
        folder.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=folder, suffix=".zip", delete=False) as t:
            pass
        try:
            tables = {p["id"]: summary.table(rows) for p in projects if (rows := _accepted(st, p))}
            archive.pack(st, Path(t.name), projects, jobs, user["name"], tables, atlas, about)
            return Path(t.name)
        except BaseException:
            Path(t.name).unlink(missing_ok=True)
            raise
    z = await run_in_threadpool(make)
    name = archive.safe(projects[0]["name"]) if len(projects) == 1 else "SpinalAtlas, проекты" if projects else "SpinalAtlas, правки атласа"
    return FileResponse(z, filename=f"{name}.zip", media_type="application/zip", background=BackgroundTask(z.unlink, missing_ok=True))


@router.post("/archive", status_code=201)
async def load(request: Request, file: Optional[UploadFile] = File(None), staging_id: Optional[str] = Form(None),
               preview: bool = False, resolutions: str = Form("{}", max_length=1 << 20),
               mode: Literal["merge", "copy"] = Form("merge"),
               copy_name: Optional[str] = Form(None, max_length=120),
               inspect: str | None = Query(None, pattern=r"^[a-f0-9]{64}$"),
               user: dict = Depends(researcher)):
    """Загружает архив. При preview возвращает staging_id, чтобы не передавать большой ZIP повторно."""
    try:
        choices = json.loads(resolutions)
    except (ValueError, RecursionError) as exc:
        raise HTTPException(422, "решения о версиях должны быть объектом JSON") from exc
    _validate_choices(choices)
    if inspect and not preview:
        raise HTTPException(422, "сравнение версий доступно только при предварительном просмотре")
    if file is None and not staging_id:
        raise HTTPException(422, "приложите файл архива или укажите staging_id")
    st = request.app.state
    folder = st.workspace / "state" / "uploads"
    folder.mkdir(parents=True, exist_ok=True)
    if file is None and staging_id:
        staged_zip, staged_meta = _resolve_staged(st.workspace, staging_id, user["name"])
        unpacked_dir = _staged_dir(st.workspace) / f"{staging_id}.unpacked"
        if (unpacked_dir / "index.json").is_file():
            data = await run_in_threadpool(archive.Unpacked.from_staged, unpacked_dir)
            out = await st.transfer.apply(data, user["name"], preview, choices, inspect, mode=mode, copy_name=copy_name)
        else:
            with tempfile.TemporaryDirectory(dir=folder) as work:
                data = await run_in_threadpool(archive.unpack, staged_zip, Path(work))
                out = await st.transfer.apply(data, user["name"], preview, choices, inspect, mode=mode, copy_name=copy_name)
        if not preview:
            staged_zip.unlink(missing_ok=True)
            staged_meta.unlink(missing_ok=True)
            shutil.rmtree(unpacked_dir, ignore_errors=True)
        elif isinstance(out, dict):
            return {**out, "staging_id": staging_id}
        return out
    _cleanup_staged(st.workspace)
    tmp, size = folder / f"{uuid.uuid4().hex}.zip", 0
    limit = st.settings.max_archive_mb << 20
    staged_kept = False
    try:
        with open(tmp, "wb") as f:
            while block := await file.read(1 << 20):
                size += len(block)
                if size > limit:
                    raise HTTPException(413, f"архив больше {st.settings.max_archive_mb} МБ")
                await run_in_threadpool(f.write, block)
        if preview and not inspect:
            sid = uuid.uuid4().hex
            sdir = _staged_dir(st.workspace, create=True)
            unpacked_dir = sdir / f"{sid}.unpacked"
            unpacked_dir.mkdir(parents=True, exist_ok=True)
            try:
                data = await run_in_threadpool(archive.unpack, tmp, unpacked_dir)
                await run_in_threadpool(data.save_index)
                out = await st.transfer.apply(data, user["name"], True, choices, None, mode=mode, copy_name=copy_name)
            except BaseException:
                shutil.rmtree(unpacked_dir, ignore_errors=True)
                raise
            tmp.replace(sdir / f"{sid}.zip")
            (sdir / f"{sid}.json").write_text(json.dumps({"user": user["name"], "created_at": time.time(), "updated_at": time.time()}), encoding="utf-8")
            staged_kept = True
            return {**out, "staging_id": sid}
        with tempfile.TemporaryDirectory(dir=folder) as work:
            data = await run_in_threadpool(archive.unpack, tmp, Path(work))
            out = await st.transfer.apply(data, user["name"], preview, choices, inspect, mode=mode, copy_name=copy_name)
        return out
    finally:
        if not staged_kept:
            tmp.unlink(missing_ok=True)


# --- Возобновляемая чанковая загрузка и фоновые задачи импорта ---

@router.post("/archive/uploads", status_code=201)
def start_upload(request: Request, body: UploadStart, user: dict = Depends(researcher)):
    """Открывает или возобновляет сессию чанковой загрузки большого ZIP-архива."""
    st = request.app.state
    limit = st.settings.max_archive_mb << 20
    if body.size > limit:
        raise HTTPException(413, f"архив больше {st.settings.max_archive_mb} МБ")
    _cleanup_staged(st.workspace)
    sdir = _staged_dir(st.workspace, create=True)
    if body.fingerprint:
        for meta in sdir.glob("*.json"):
            try:
                info = json.loads(meta.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            if info.get("user") == user["name"] and info.get("fingerprint") == body.fingerprint and info.get("size") == body.size:
                part = sdir / f"{meta.stem}.part"
                if part.is_file():
                    offset = part.stat().st_size
                    if 0 <= offset <= body.size:
                        info["updated_at"] = time.time()
                        write_json(meta, info)
                        return {"upload_id": meta.stem, "offset": offset, "size": body.size, "chunk_size": UPLOAD_CHUNK_SIZE, "resumed": offset > 0, "complete": offset == body.size}
    uid = uuid.uuid4().hex
    (sdir / f"{uid}.part").touch()
    meta_data = {"user": user["name"], "filename": body.filename, "size": body.size, "fingerprint": body.fingerprint,
                 "created_at": time.time(), "updated_at": time.time()}
    write_json(sdir / f"{uid}.json", meta_data)
    return {"upload_id": uid, "offset": 0, "size": body.size, "chunk_size": UPLOAD_CHUNK_SIZE, "resumed": False, "complete": False}


@router.get("/archive/uploads/{upload_id}")
def upload_status(request: Request, upload_id: str, user: dict = Depends(researcher)):
    """Возвращает текущее смещение сессии чанковой загрузки для ресинхронизации после обрыва."""
    st = request.app.state
    with _upload_lock(st, upload_id):
        part, meta = _resolve_staged(st.workspace, upload_id, user["name"])
        info = json.loads(meta.read_text(encoding="utf-8"))
        total = int(info.get("size") or 0)
        offset = part.stat().st_size
    return {"upload_id": upload_id, "offset": offset, "size": total, "chunk_size": UPLOAD_CHUNK_SIZE, "complete": offset == total}


@router.patch("/archive/uploads/{upload_id}")
async def append_upload(request: Request, upload_id: str, offset: int = Query(..., ge=0), user: dict = Depends(researcher)):
    """Дописывает очередной чанк архива строго по смещению offset."""
    st = request.app.state
    chunk = await request.body()
    if len(chunk) > MAX_CHUNK_SIZE:
        raise HTTPException(413, "размер фрагмента превышает допустимый предел")

    def write_chunk() -> tuple[int, int]:
        with _upload_lock(st, upload_id):
            part, meta = _resolve_staged(st.workspace, upload_id, user["name"])
            info = json.loads(meta.read_text(encoding="utf-8"))
            total = int(info.get("size") or 0)
            cur = part.stat().st_size
            if offset != cur:
                raise HTTPException(409, f"ожидалось смещение {cur}, получено {offset}")
            if cur + len(chunk) > total:
                raise HTTPException(413, "передано больше байт, чем указано в размере файла")
            with open(part, "ab") as f:
                f.write(chunk)
            new_off = cur + len(chunk)
            info["updated_at"] = time.time()
            write_json(meta, info)
            return new_off, total

    new_offset, total = await run_in_threadpool(write_chunk)
    return {"upload_id": upload_id, "offset": new_offset, "size": total, "complete": new_offset == total}


@router.delete("/archive/uploads/{upload_id}", status_code=204)
def cancel_upload(request: Request, upload_id: str, user: dict = Depends(researcher)):
    """Отменяет незавершённую загрузку и удаляет временные файлы."""
    st = request.app.state
    with _upload_lock(st, upload_id):
        if any(t.get("upload_id") == upload_id and t.get("state") == "running" for t in _tasks(st).values()):
            raise HTTPException(409, "архив уже обрабатывается в фоне")
        part, meta = _resolve_staged(st.workspace, upload_id, user["name"])
        part.unlink(missing_ok=True)
        meta.unlink(missing_ok=True)
        shutil.rmtree(_staged_dir(st.workspace) / f"{upload_id}.unpacked", ignore_errors=True)


@router.post("/archive/uploads/{upload_id}/run", status_code=202)
async def run_upload(request: Request, upload_id: str, body: RunUploadBody, user: dict = Depends(researcher)):
    """Запускает фоновую проверку (preview) или применение уже загруженного архива без повторной распаковки."""
    st = request.app.state
    _validate_choices(body.resolutions)
    if body.inspect and not body.preview:
        raise HTTPException(422, "сравнение версий доступно только при предварительном просмотре")
    with _upload_lock(st, upload_id):
        if any(t.get("upload_id") == upload_id and t.get("state") == "running" for t in _tasks(st).values()):
            raise HTTPException(409, "этот архив уже проверяется или загружается, дождитесь завершения")
        part, meta = _resolve_staged(st.workspace, upload_id, user["name"])
        info = json.loads(meta.read_text(encoding="utf-8"))
        total = int(info.get("size") or 0)
        if part.stat().st_size != total:
            raise HTTPException(409, f"файл загружен не полностью ({part.stat().st_size} из {total} байт)")

        task_id = uuid.uuid4().hex
        now = time.time()
        task = {
            "task_id": task_id,
            "upload_id": upload_id,
            "user": user["name"],
            "filename": info.get("filename") or "archive.zip",
            "preview": body.preview,
            "mode": body.mode,
            "copy_name": body.copy_name or "",
            "state": "running",
            "stage": "unpacking",
            "files_done": 0,
            "files_total": 0,
            "bytes_done": 0,
            "bytes_total": total,
            "result": None,
            "error": None,
            "status_code": None,
            "created_at": now,
            "updated_at": now,
        }
        _tasks(st)[task_id] = task
        _save_task(st.workspace, task)
    sdir = _staged_dir(st.workspace, create=True)
    unpacked_dir = sdir / f"{upload_id}.unpacked"

    def on_progress(fd: int, ft: int, bd: int, bt: int) -> None:
        task["files_done"] = fd
        task["files_total"] = ft
        task["bytes_done"] = bd
        task["bytes_total"] = bt
        task["updated_at"] = time.time()

    async def worker() -> None:
        try:
            if (unpacked_dir / "index.json").is_file():
                data = await run_in_threadpool(archive.Unpacked.from_staged, unpacked_dir)
                task["files_done"] = task["files_total"] = len(data.files)
            else:
                shutil.rmtree(unpacked_dir, ignore_errors=True)
                unpacked_dir.mkdir(parents=True, exist_ok=True)
                try:
                    data = await run_in_threadpool(archive.unpack, part, unpacked_dir, on_progress=on_progress)
                    await run_in_threadpool(data.save_index)
                except BaseException:
                    shutil.rmtree(unpacked_dir, ignore_errors=True)
                    raise
            task["stage"] = "previewing" if body.preview else "applying"
            task["updated_at"] = time.time()
            _save_task(st.workspace, task)
            out = await st.transfer.apply(data, user["name"], body.preview, body.resolutions, body.inspect, mode=body.mode, copy_name=body.copy_name)
            with _upload_lock(st, upload_id):
                if not body.preview:
                    part.unlink(missing_ok=True)
                    meta.unlink(missing_ok=True)
                    shutil.rmtree(unpacked_dir, ignore_errors=True)
                else:
                    info["updated_at"] = time.time()
                    write_json(meta, info)
                    if isinstance(out, dict):
                        out = {**out, "staging_id": upload_id, "upload_id": upload_id}
            task["result"] = out
            task["state"] = "done"
            task["stage"] = "done"
            task["updated_at"] = time.time()
            _save_task(st.workspace, task)
        except (SectionError, EditError) as exc:
            task["state"] = "failed"
            task["stage"] = "failed"
            task["status_code"] = exc.status
            task["error"] = str(exc)
            task["updated_at"] = time.time()
            _save_task(st.workspace, task)
        except HTTPException as exc:
            task["state"] = "failed"
            task["stage"] = "failed"
            task["status_code"] = exc.status_code
            task["error"] = str(exc.detail)
            task["updated_at"] = time.time()
            _save_task(st.workspace, task)
        except Exception as exc:
            task["state"] = "failed"
            task["stage"] = "failed"
            task["status_code"] = 500
            task["error"] = str(exc)[:300]
            task["updated_at"] = time.time()
            _save_task(st.workspace, task)

    asyncio.create_task(worker())
    return _task_view(task)


@router.get("/archive/tasks")
def list_archive_tasks(request: Request, user: dict = Depends(researcher)):
    """Список активных и недавних фоновых задач импорта текущего пользователя."""
    mine = [_task_view(t) for t in _tasks(request.app.state).values() if t["user"] == user["name"]]
    return sorted(mine, key=lambda x: x["created_at"], reverse=True)


@router.get("/archive/tasks/{task_id}")
def get_archive_task(request: Request, task_id: str, user: dict = Depends(researcher)):
    t = _tasks(request.app.state).get(task_id)
    if t is None:
        raise HTTPException(404, "задача импорта не найдена")
    if t["user"] != user["name"]:
        raise HTTPException(403, "эта задача импорта принадлежит другому пользователю")
    return _task_view(t)


@router.delete("/archive/tasks/{task_id}", status_code=204)
def dismiss_archive_task(request: Request, task_id: str, user: dict = Depends(researcher)):
    tasks_map = _tasks(request.app.state)
    t = tasks_map.get(task_id)
    if t is None:
        return
    if t["user"] != user["name"]:
        raise HTTPException(403, "эта задача импорта принадлежит другому пользователю")
    tasks_map.pop(task_id, None)
    (_tasks_dir(request.app.state.workspace) / f"{task_id}.json").unlink(missing_ok=True)
