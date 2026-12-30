"""API курса. Одинаковое у сервера и клиента: различается только то, можно ли запускать код."""
from __future__ import annotations

import json
import logging
import os
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Callable

import httpx
from fastapi import APIRouter, Depends, FastAPI, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from ..server.relay import relay
from ..server.sections import write_json
from ..worker import process_tree
from . import catalog, checks, samples
from .lessons import LESSONS, Copy, Trouble
from .practice import Practice, PracticeError
from .progress import Progress, complete
from .sandbox import SandboxError, Sandboxes

log = logging.getLogger("spinalatlas.learn")

CODE_ELSEWHERE = "Задания с кодом выполняются только на вашей машине: установите SpinalAtlas (роль «клиент и обучение») и откройте курс там"


class Answers(BaseModel):
    answers: dict[str, str] = Field(..., max_length=50)


class Track(BaseModel):
    track: str


class Save(BaseModel):
    path: str = Field(..., max_length=200)
    text: str = Field(..., max_length=400_000)
    sha: str


def _judge(uid: str, folder: Path, env: dict) -> list[dict]:
    p = process_tree.spawn([sys.executable, "-m", "spinalatlas.learn.judge", uid, str(folder)], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL,
                           env={**os.environ, **env, "PYTHONIOENCODING": "utf-8"}, cwd=str(folder))
    try:
        out, _ = p.communicate(timeout=600)
        return json.loads(out.decode("utf-8").strip().splitlines()[-1])
    except subprocess.TimeoutExpired:
        return [{"ok": False, "text": "Проверка шла дольше 10 минут и остановлена: нет ли в программе вечного цикла?"}]
    except (ValueError, IndexError):
        return [{"ok": False, "text": "Программа завершилась аварийно и ничего не ответила."}]
    finally:
        process_tree.stop(p)


def make_router(app: FastAPI, root: Path, user: Callable, code: bool, env: Callable[[], dict]) -> APIRouter:
    """user — зависимость, возвращающая ученика; code — разрешён ли запуск программ на этой машине."""
    r = APIRouter(prefix="/learn")
    runner: dict[str, Practice] = {}
    training = app.state.sandboxes = Sandboxes(root)
    http = app.state.learn_http = httpx.AsyncClient(timeout=httpx.Timeout(300, connect=8))

    def practice() -> Practice:
        if not code:
            raise HTTPException(403, CODE_ELSEWHERE)
        if "p" not in runner:
            runner["p"] = Practice(root, env())
        return runner["p"]

    def unit(uid: str) -> dict:
        u = catalog.load()["units"].get(uid)
        if u is None:
            raise HTTPException(404, "нет такого урока")
        return u

    def coding(uid: str) -> dict:
        u = unit(uid)
        if u["kind"] != "code":
            raise HTTPException(404, "в этом уроке нет задания с кодом")
        return u

    @r.get("")
    def program(me: dict = Depends(user)):
        c, p = catalog.load(), Progress(root, me["name"])
        track = p.load()["track"]
        track = track if track in catalog.TRACKS else catalog.DEFAULT  # маршруты прежних сборок
        rows = []
        for u in c["units"].values():
            m = p.unit(u)
            rows.append({k: u[k] for k in ("id", "title", "group", "minutes", "tracks", "goal", "kind")} |
                        {"quiz_done": bool(m.get("quiz_at")), "task_done": bool(m.get("task_at")), "done": complete(u, m), "updated": bool(m.get("before")), "started": bool(m.get("answers") or m.get("hints") or m.get("begun_at"))})
        following = next((x["id"] for x in rows if track in x["tracks"] and not x["done"]), None)
        return {"groups": c["groups"], "tracks": catalog.TRACKS, "about": catalog.ABOUT, "track": track, "units": rows, "next": following, "code": code, "reviewed": c["reviewed"]}

    @r.put("/track", status_code=204)
    def choose(body: Track, me: dict = Depends(user)):
        if body.track not in catalog.TRACKS:
            raise HTTPException(422, "нет такого маршрута")
        Progress(root, me["name"]).change(lambda d: d.update(track=body.track))

    @r.get("/units/{uid}")
    def lesson(uid: str, me: dict = Depends(user)):
        c, u = catalog.load(), unit(uid)
        m = Progress(root, me["name"]).unit(u)
        terms = {k: c["glossary"][k] for k in catalog.glossary_refs(u["text"])}
        return {**{k: u[k] for k in ("id", "title", "group", "minutes", "goal", "kind", "text")}, "task": u.get("task"), "sample": u.get("sample"), "glossary": terms, "quiz": catalog.public_quiz(u),
                "answers": m.get("answers", {}), "quiz_done": bool(m.get("quiz_at")), "task_done": bool(m.get("task_at")), "hints": u.get("hints", [])[:m.get("hints", 0)],
                "hints_total": len(u.get("hints", [])), "code": code, "code_elsewhere": CODE_ELSEWHERE if u["kind"] == "code" and not code else None}

    @r.post("/units/{uid}/quiz")
    def quiz(uid: str, body: Answers, me: dict = Depends(user)):
        return Progress(root, me["name"]).answer(unit(uid), body.answers)

    @r.post("/units/{uid}/hint")
    def hint(uid: str, me: dict = Depends(user)):
        u, p = unit(uid), Progress(root, me["name"])
        n = min(p.unit(u).get("hints", 0) + 1, len(u.get("hints", [])))
        p.update(u, hints=n)
        return {"hints": u.get("hints", [])[:n]}

    @r.post("/units/{uid}/check")
    async def check(request: Request, uid: str, me: dict = Depends(user)):
        u = unit(uid)
        if u["kind"] == "quiz":
            raise HTTPException(404, "в этом уроке только вопросы")
        if u["kind"] == "training":
            c = training.copy(me["name"])
            if not c.alive:
                raise HTTPException(409, "учебная копия остановлена: откройте урок заново, сделанное сохранилось")
            lines = await run_in_threadpool(lambda: LESSONS[uid].check(Copy(c.url, root, seen=lambda: training.seen(me["name"], uid))))
        elif u["kind"] == "code":
            p = practice()
            if p.running:
                raise HTTPException(409, "программа ещё выполняется: дождитесь её конца")
            lines = await run_in_threadpool(_judge, uid, p.folder(uid), p.env)
        else:
            # Запросы идут в это же приложение с cookie и токеном ученика: видно ровно то, что доступно ему
            keep = {k: v for k, v in request.headers.items() if k in ("cookie", "authorization")}
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://127.0.0.1", headers=keep, timeout=30) as http:
                async def get(path: str):
                    a = await http.get(f"/api/v1{path}")
                    return a.json() if a.status_code == 200 else None
                lines = await checks.SYSTEM[u["check"]](checks.World(get, root, me.get("server_name", me["name"])))
        passed = bool(lines) and all(x["ok"] for x in lines)
        if passed:
            await run_in_threadpool(lambda: Progress(root, me["name"]).update(u, task_at=time.time()))
        return {"passed": passed, "lines": lines}

    # --- учебная копия ---
    def prepare(uid: str, me: dict) -> None:
        """В отдельном потоке: запустить копию и приготовить материалы урока. Ход виден в stage."""
        c = training.copy(me["name"])
        try:
            training.ensure(me["name"])
            c.stage = {"state": "preparing", "text": "Готовлю материалы урока", "unit": uid}

            def say(text: str) -> None:
                c.used, c.stage = time.monotonic(), {"state": "preparing", "text": text, "unit": uid}
            les = LESSONS[uid]
            links = les.prepare(Copy(c.url, root, say))
            c.stage = {"state": "ready", "text": "", "unit": uid, "links": links, "start": les.start.format(**links), "files": [f"{n}.png" for n in les.files]}
            write_json(c.folder / "lesson.json", c.stage)
        except (SandboxError, Trouble, httpx.HTTPError, OSError, KeyError) as e:
            log.exception("урок %s", uid)
            c.stage = {"state": "failed", "text": str(e) or "учебная копия не запустилась", "unit": uid}

    @r.post("/units/{uid}/begin", status_code=202)
    def begin(uid: str, me: dict = Depends(user)):
        """Открыть урок в учебной копии. Материалы, которые уже есть, заново не готовятся."""
        if unit(uid)["kind"] != "training":
            raise HTTPException(404, "этот урок проходит без учебной копии")
        c = training.copy(me["name"])
        with c.lock:
            if c.stage["state"] in ("starting", "preparing"):
                if c.stage["unit"] == uid:
                    return c.stage
                raise HTTPException(409, "ещё готовятся материалы другого урока: подождите немного")
            c.stage = {"state": "starting", "text": "Запускаю учебную копию", "unit": uid}
        Progress(root, me["name"]).update(unit(uid), begun_at=time.time())
        threading.Thread(target=prepare, args=(uid, me), daemon=True, name=f"lesson-{uid}").start()
        return c.stage

    @r.get("/training")
    def stage(me: dict = Depends(user)):
        c = training.copy(me["name"])
        c.used = time.monotonic()
        if c.stage["state"] == "ready" and not c.alive:
            c.stage = {"state": "off", "text": "", "unit": c.stage["unit"]}
        return {**c.stage, "alive": c.alive}

    @r.post("/training/reset", status_code=204)
    def restart(me: dict = Depends(user)):
        try:
            training.reset(me["name"])
        except SandboxError as e:
            raise HTTPException(409, str(e)) from e

    @app.api_route("/training/api/v1/{path:path}", methods=["GET", "POST", "PUT", "PATCH", "DELETE"], include_in_schema=False)
    async def inside(request: Request, path: str, me: dict = Depends(user)):
        """Запросы страниц учебной копии. Копия у каждого своя: чужую открыть нельзя."""
        c = training.copy(me["name"])
        if not c.alive:
            raise HTTPException(410, "учебная копия остановлена: откройте урок заново")
        if path.startswith(("learn", "remote/", "help")):
            raise HTTPException(404, "нет такого адреса")
        q = request.scope["query_string"].decode("latin-1")
        stage, c.used = c.stage, time.monotonic()
        try:
            response = await relay(http, request, c.url, "/training")
        except httpx.TransportError as e:
            raise HTTPException(503, "учебная копия не отвечает") from e
        if 200 <= response.status_code < 300:
            stream = response.body_iterator

            async def completed():
                async for block in stream:
                    yield block
                # Ошибку, оборванную передачу или ответ из прошлого урока не засчитываем.
                if stage is c.stage:
                    training.note(c, request.method, f"/{path}{'?' + q if q else ''}")

            response.body_iterator = completed()
        return response

    @r.get("/samples/{name}")
    def sample(name: str, _: dict = Depends(user)):
        if name not in samples.names():
            raise HTTPException(404, "нет такого файла")
        return FileResponse(samples.sample(root, name), filename=name)

    @r.get("/illustrations/{name}")
    def illustration(name: str, _: dict = Depends(user)):
        folder = catalog.COURSES / "illustrations"
        p = (folder / name).resolve()
        if p.parent != folder or not p.is_file():
            raise HTTPException(404, "нет такого рисунка")
        return FileResponse(p, headers={"Cache-Control": "private, max-age=86400"})

    # --- код ---
    @r.get("/code/{uid}")
    def files(uid: str, _: dict = Depends(user)):
        coding(uid)
        p = practice()
        return {"folder": str(p.folder(uid)), "files": p.files(uid)}

    @r.get("/code/{uid}/file")
    def read(uid: str, path: str, _: dict = Depends(user)):
        coding(uid)
        return practice().read(uid, path)

    @r.put("/code/{uid}/file")
    def save(uid: str, body: Save, _: dict = Depends(user)):
        coding(uid)
        return practice().save(uid, body.path, body.text, body.sha)

    @r.post("/code/{uid}/run", status_code=204)
    def run(uid: str, me: dict = Depends(user)):
        u = coding(uid)
        p = practice()
        extra_env = None
        if u.get("copy"):  # команды этого урока работают в учебной копии: в настоящие проекты учебный срез не попадёт
            try:
                extra_env = {"SPINALATLAS_URL": training.ensure(me["name"]).url, "SPINALATLAS_TOKEN": ""}
            except SandboxError as e:
                raise HTTPException(503, str(e)) from e
        p.start(uid, extra_env=extra_env)

    @r.post("/code/{uid}/stop", status_code=204)
    def stop(uid: str, _: dict = Depends(user)):
        coding(uid)
        practice().stop()

    @r.get("/code/{uid}/run")
    def status(uid: str, offset: int = 0, _: dict = Depends(user)):
        coding(uid)
        return practice().status(uid, max(0, offset))

    @r.post("/code/{uid}/reset", status_code=204)
    def reset(uid: str, _: dict = Depends(user)):
        coding(uid)
        practice().reset(uid)

    return r


__all__ = ["PracticeError", "make_router"]
