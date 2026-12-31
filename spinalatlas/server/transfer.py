"""Перенос архива. До решения очереди видна старая версия, после — только полная новая.

Каталог подготовки и рабочие данные на одном диске. Файл current.json переживает
перезапуск. Перемещения можно продолжить: уже перенесённый файл исчезает из stage.
"""
from __future__ import annotations

import asyncio
import json
import os
import shutil
import uuid
from contextlib import asynccontextmanager
from pathlib import Path
from types import SimpleNamespace

from fastapi import HTTPException
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse

from ..orchestrator.store import replace_dir
from . import archive
from .atlas_edit import AtlasEdits, EditError
from .projects import Projects
from .sections import SectionError, Sections, write_json


def _stage(st, data: archive.Unpacked, author: str, root: Path, preview: bool, resolutions: dict | None, inspect: str | None, *, mode: str = "merge", copy_name: str | None = None) -> tuple[dict, list[dict], dict]:
    """Копируем только описания и правки. Исходные изображения и старые runs не дублируем."""
    ws = st.workspace
    root.mkdir(parents=True)
    patterns = ["projects/*/project.json", "projects/*/series.json", "projects/*/questions.json", "projects/*/history/questions-*.json",
                "images/*/section.json", "state/trash/*/project.json", "state/trash/*/image/section.json",
                "state/trash/*-project-*/sections/*/image/section.json"]
    if data.m["atlas"]:
        patterns += ["atlas_edits/*.json", "atlas_edits/regions/*.geojson", "atlas_edits/history/*.json"]
    for folder in (ws / "annotations").glob("*"):
        if folder.is_dir():
            (root / "annotations" / folder.name).mkdir(parents=True)
    # Только эти срезы могут получить новую правку.
    hashes = {s["sha256"] for s in data.m["sections"]}
    patterns.extend(f"annotations/{s['id']}/**/*.json" for s in st.sections.all() if s["sha256"] in hashes)
    copied = []
    for pattern in patterns:
        for src in ws.glob(pattern):
            dst = root / src.relative_to(ws)
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(src, dst)
            copied.append((src, dst))
    sections = Sections(root)
    stage = SimpleNamespace(workspace=root, sections=sections, projects=Projects(root, sections),
                            atlas=AtlasEdits(root), existing=ws, known={})
    report, rows = archive.place(stage, data, author, preview=preview, resolutions=resolutions, inspect=inspect, mode=mode, copy_name=copy_name)
    for src, dst in copied:
        if dst.read_bytes() == src.read_bytes():
            dst.unlink()
    return report, rows, stage.known


class Transfer:
    def __init__(self, st):
        self.st = st
        self.folder = st.workspace / "state" / "imports"
        self.journal = self.folder / "current.json"
        self.entry = asyncio.Lock()
        self.readers = 0
        self.idle = asyncio.Event()
        self.idle.set()

    @asynccontextmanager
    async def _read(self):
        async with self.entry:
            await self._recover()
            self.readers += 1
            self.idle.clear()
        try:
            yield
        finally:
            self.readers -= 1
            if not self.readers:
                self.idle.set()

    async def guard(self, request, call_next):
        """Обычные запросы идут параллельно. Загрузка ZIP, проверка контрольных сумм и связь вычислителей их не задерживают."""
        path = request.url.path.rstrip("/")
        if (not path.startswith("/api/v1/") or path == "/api/v1/health"
                or path.startswith("/api/v1/remote/worker/")
                or path.startswith("/api/v1/archive/uploads")
                or path.startswith("/api/v1/archive/tasks")
                or (request.method == "POST" and path == "/api/v1/archive")):
            return await call_next(request)
        try:
            async with self._read():
                return await call_next(request)
        except HTTPException as e:
            return JSONResponse({"detail": e.detail}, status_code=e.status_code)

    def _finish(self, op: dict, committed: bool) -> None:
        ws = self.st.workspace
        root = self.folder / op["operation"]
        if committed:
            for src in root.rglob("*"):
                if src.is_file():
                    dst = ws / src.relative_to(root)
                    dst.parent.mkdir(parents=True, exist_ok=True)
                    os.replace(src, dst)
        else:
            for job in op["runs"]:
                run = ws / "runs" / job
                if run.exists() and not (root / "runs" / job).exists():
                    replace_dir(run, root / "runs" / job)
        self.journal.unlink()
        shutil.rmtree(root, ignore_errors=True)

    async def _recover(self) -> bool:
        if not self.journal.is_file():
            return False
        op = json.loads(self.journal.read_text(encoding="utf-8"))
        committed = op["committed"]
        if committed is None:
            # Отсутствие ответа не означает отказа. Оркестратор одним действием
            # либо подтверждает готовую запись, либо блокирует запоздалый adopt.
            committed = await self.st.queue.call("POST", f"/imports/{op['operation']}/resolve")
            if not isinstance(committed, bool):
                raise HTTPException(503, "ожидается подтверждение переноса от очереди")
        await run_in_threadpool(self._finish, op, committed)
        return committed

    def _prepare(self, op: dict) -> None:
        root = self.folder / op["operation"]
        write_json(self.journal, op)
        for job in op["runs"]:
            replace_dir(root / "runs" / job, self.st.workspace / "runs" / job)
        if op["runs"]:
            op["committed"] = None
            write_json(self.journal, op)

    async def _check_known(self, known: dict) -> None:
        """Одной одноимённой папки runs недостаточно, в очереди тоже должна быть запись."""
        for sid, missing in known.items():
            query = {"section": sid, "state": "done", "limit": 500}
            while missing:
                page = await self.st.queue.call("GET", "/jobs", params=query)
                for j in page:
                    if j["section"] == sid and missing.get(j["id"]) == j["type"]:
                        missing.pop(j["id"])
                if missing and (len(page) < query["limit"] or query.get("before") == page[-1]["seq"]):
                    raise SectionError(f"для расчёта {next(iter(missing))} есть файлы, но нет соответствующего задания", 409)
                if missing:
                    query["before"] = page[-1]["seq"]

    async def apply(self, data: archive.Unpacked, author: str, preview: bool, resolutions: dict | None = None, inspect: str | None = None, *, mode: str = "merge", copy_name: str | None = None) -> dict:
        if preview:
            async with self._read():
                token = uuid.uuid4().hex
                root = self.folder / token
                try:
                    try:
                        report, _, known = await run_in_threadpool(_stage, self.st, data, author, root, True, resolutions, inspect, mode=mode, copy_name=copy_name)
                        await self._check_known(known)
                    except (SectionError, EditError):
                        raise
                    except (KeyError, TypeError, ValueError, AttributeError) as e:
                        raise SectionError(f"описание в архиве неполное: {str(e)[:200]}", 422) from e
                    return report
                finally:
                    if root.exists():
                        await run_in_threadpool(shutil.rmtree, root, ignore_errors=True)
        async with self.entry:
            await self.idle.wait()
            await self._recover()
            token = uuid.uuid4().hex
            root = self.folder / token
            try:
                try:
                    report, rows, known = await run_in_threadpool(_stage, self.st, data, author, root, False, resolutions, inspect, mode=mode, copy_name=copy_name)
                    await self._check_known(known)
                except (SectionError, EditError):
                    raise
                except (KeyError, TypeError, ValueError, AttributeError) as e:
                    raise SectionError(f"описание в архиве неполное: {str(e)[:200]}", 422) from e
                op = {"operation": token, "runs": [r["id"] for r in rows], "committed": not rows}
                await run_in_threadpool(self._prepare, op)
                if rows:
                    try:
                        await self.st.queue.call("POST", "/jobs/adopt", {"operation": token, "jobs": rows})
                    except HTTPException as e:
                        if e.status_code < 500:
                            await run_in_threadpool(self._finish, op, False)
                            raise
                        if await self._recover():
                            return report
                        raise
                    write_json(self.journal, {**op, "committed": True})
                await run_in_threadpool(self._finish, op, True)
                return report
            finally:
                if not self.journal.exists() and root.exists():
                    await run_in_threadpool(shutil.rmtree, root, ignore_errors=True)
