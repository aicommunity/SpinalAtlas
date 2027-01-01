"""Задачи, их журналы и файлы результата, проверки качества."""
from __future__ import annotations

import hashlib
import json
import tempfile
import zipfile
from functools import lru_cache
from pathlib import Path
from typing import Any, Literal, Optional

import numpy as np
from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from starlette.background import BackgroundTask

from ... import __version__
from ...core import evals, figure, io, report, section_edit
from ...core.paths import RESOURCES, use_workspace
from ...core.pipeline import turned
from ...core.regions import ORDER
from ...core.segments import about
from ...orchestrator.store import QueueError, inside
from ...tasks.builtin import MAP_VERSION, RESEARCH_VERSION
from .. import view
from ..access import RANK, observer, researcher
from ..projects import AGES
from ..sections import rotate
from .system import attached

router = APIRouter()
# Отчёт — готовая страница. Показывается без скриптов и без доступа к сеансу пользователя
REPORT_CSP = "sandbox allow-popups; default-src 'none'; img-src data:; style-src 'unsafe-inline'"
TYPES = {".json": "application/json", ".geojson": "application/json", ".csv": "text/csv; charset=utf-8", ".html": "text/html; charset=utf-8", ".txt": "text/plain; charset=utf-8",
         ".yaml": "text/plain; charset=utf-8", ".png": "image/png", ".jpg": "image/jpeg", ".tif": "image/tiff"}


class Item(BaseModel):
    type: str
    params: dict[str, Any] = Field(default_factory=dict)
    title: Optional[str] = None
    priority: int = Field(0, ge=-10, le=10)
    after: list[int] = Field(default_factory=list)


class Submit(BaseModel):
    items: list[Item] = Field(..., min_length=1, max_length=50)


@router.get("/tasks", dependencies=[Depends(observer)])
async def task_types(request: Request):
    return await request.app.state.queue.call("GET", "/tasks")


@router.get("/jobs", dependencies=[Depends(observer)])
async def jobs(request: Request):
    allowed = {k: v for k, v in request.query_params.items() if k in ("state", "section", "group", "type", "limit", "before")}
    st = request.app.state
    rows = await st.queue.call("GET", "/jobs", params=allowed)
    if sid := allowed.get("section"):
        s = st.sections.get(sid)
        rows = [j for j in rows if j["state"] != "done" or st.results.matches(j["id"], s)]
    return rows


@router.post("/jobs", status_code=201)
async def submit(request: Request, body: Submit, user: dict = Depends(researcher)):
    if any((item.type in ("section.myelin", "section.neurons", "section.borders") and item.params.get("map_version", MAP_VERSION) != MAP_VERSION)
           or (item.type in ("section.myelin", "section.neurons") and item.params.get("research_version", RESEARCH_VERSION) != RESEARCH_VERSION) for item in body.items):
        raise HTTPException(422, "прежняя версия расчёта доступна только при повторе замороженных входов")
    return await request.app.state.queue.call("POST", "/jobs", {**body.model_dump(), "created_by": user["name"]})


@router.get("/jobs/{job_id}", dependencies=[Depends(observer)])
async def job(request: Request, job_id: str):
    return await request.app.state.queue.call("GET", f"/jobs/{_id(job_id)}")


def _id(job_id: str) -> str:
    if not job_id.isalnum() or len(job_id) > 32:
        raise HTTPException(404, "нет такой задачи")
    return job_id


async def _own(request: Request, job_id: str, user: dict) -> str:
    """Исследователь управляет своими задачами, администратор — любыми."""
    j = await request.app.state.queue.call("GET", f"/jobs/{_id(job_id)}")
    if j["created_by"] != user["name"] and RANK[user["role"]] < RANK["admin"]:
        raise HTTPException(403, f"задачу поставил {j['created_by']}: остановить её может он или администратор")
    return job_id


@router.post("/jobs/{job_id}/cancel")
async def cancel(request: Request, job_id: str, user: dict = Depends(researcher)):
    return await request.app.state.queue.call("POST", f"/jobs/{await _own(request, job_id, user)}/cancel")


@router.post("/jobs/{job_id}/retry")
async def retry(request: Request, job_id: str, user: dict = Depends(researcher)):
    return await request.app.state.queue.call("POST", f"/jobs/{await _own(request, job_id, user)}/retry")


@router.post("/jobs/{job_id}/repeat", status_code=201)
async def repeat(request: Request, job_id: str, user: dict = Depends(researcher)):
    """Новый расчёт из тех же входов, даже если разметку или атлас с тех пор исправили."""
    st = request.app.state
    j = await st.queue.call("GET", f"/jobs/{_id(job_id)}")
    item = await run_in_threadpool(st.results.repeat, j)
    return (await st.queue.call("POST", "/jobs", {"items": [item], "created_by": user["name"]}))[0]


@router.get("/jobs/{job_id}/inputs", dependencies=[Depends(observer)])
async def inputs(request: Request, job_id: str):
    """Из чего получен результат и что с тех пор изменилось. У повтора — ещё и совпал ли он с исходным расчётом."""
    st = request.app.state
    j = await st.queue.call("GET", f"/jobs/{_id(job_id)}")
    got = st.results.frozen(job_id) if j["state"] == "done" else None
    s = next((q for q in st.sections.all() if q["id"] == j["section"]), None) if got else None
    first = j["extra"].get("repeat_of")
    return {"recorded": got and got[0], "stale": st.results.stale(job_id, s) if s else None, "repeat_of": first,
            "repeat": await run_in_threadpool(st.results.compare, first, job_id) if first and j["state"] == "done" else None}


class Again(BaseModel):
    """При неизвестной группе проекта подтвердите прежнюю поправку или явно снимите её через null."""
    params: dict[str, Any] = Field(default_factory=dict)
    source: Literal["", "cells", "points"] = ""  # откуда нейроны: найденные программой или отмеченные человеком
    age_check: str | None = None  # снимок выбора возраста в форме, не входит в параметры расчёта


class AgainItem(Again):
    job_id: str


class AgainBatch(BaseModel):
    items: list[AgainItem] = Field(min_length=1, max_length=50)


async def _again_item(st, job_id: str, body: Again, *, check: bool = False) -> dict:
    """Сначала проверить связь среза и возраст. Проверка не создаёт файлов и заданий."""
    j = await st.queue.call("GET", f"/jobs/{_id(job_id)}")
    if j["state"] != "done" or j["type"] not in ("section.myelin", "section.neurons", "section.borders"):
        raise HTTPException(409, "пересчитать можно только готовую карту пластин")
    if set(body.params) & {"image", "gray", "atlas", "cells", "points"}:
        raise HTTPException(422, "файлы входов выбирает программа")
    s = st.sections.get(j["section"])
    if not st.results.matches(job_id, s):
        raise HTTPException(409, "не удалось подтвердить соответствие карты и снимка")
    keep_borders = False
    if j["type"] == "section.borders":
        first = await st.queue.call("GET", f"/jobs/{j['params']['base']}")
        if first["section"] != s["id"] or not st.results.matches(first["id"], s):
            raise HTTPException(409, "исходная карта не соответствует снимку")
        rest = [q for q in st.results.stale(first["id"], s) or [] if q["what"] != "um_per_px"]
        keep_borders = not rest and not body.params and not body.source and (st.sections.annotation(s["id"], "borders") or {}).get("job") == first["id"]
        j = first  # изменилось то, на чём стоит правка: сначала новая карта, затем правку можно перенести на неё
    specimen = st.results.specimen(s)
    myelin = not keep_borders and j["type"] == "section.myelin"
    supported = myelin and specimen["species"] == about()["species"].casefold()
    project_age = specimen["age_group"] if supported and specimen["age_group"] in AGES else None
    previous = None
    if myelin:
        # Возраст конкретного расчёта хранится в снимке входов, в том числе у импортированной карты.
        frozen = st.results.frozen(j["id"])
        if not frozen:
            raise HTTPException(409, "не удалось подтвердить входы прежней карты")
        previous = frozen[0]["params"].get("age_group")
        if previous not in AGES:
            previous = None
    choose = supported and not project_age
    context = json.dumps([job_id, j["id"], specimen, previous, keep_borders], sort_keys=True)
    token = hashlib.sha256(context.encode()).hexdigest()
    if check:
        return {"job_id": job_id, "section": s["id"], "name": s["name"], "project": s["project"],
                "previous": previous, "project_age": project_age, "choose": choose, "age_check": token}
    if body.age_check is not None and body.age_check != token:
        raise HTTPException(409, f"Сведения о срезе «{s['name']}» изменились. Проверьте возраст заново.")
    if keep_borders:
        return st.results.with_borders(j, s)
    if choose and body.params.get("age_group") not in (*AGES, None):
        raise HTTPException(422, "params.age_group допускает только young, adult или null")
    if choose and previous and "age_group" not in body.params:
        raise HTTPException(409, f"Для среза «{s['name']}» ранее применяли возрастную поправку. "
                                 "Укажите params.age_group (young или adult) либо передайте null для расчёта без поправки.")
    p = {k: v for k, v in {**j["params"], **body.params}.items() if v is not None}
    p.pop("map_version", None)
    p.pop("research_version", None)
    p |= st.sections.inputs(s) | {"atlas": st.atlas.snapshot(), "specimen": specimen}
    if myelin:
        p["age_group"] = project_age or (body.params.get("age_group") if supported else None)
        if supported and specimen.get("age_days") is not None:
            p["age_days"] = int(specimen["age_days"])
        elif not supported:
            p.pop("age_days", None)
    item = {"type": j["type"], "title": st.sections.title(s, j["type"]), "section": s["id"]}
    if j["type"] == "section.neurons":
        if (body.source or ("points" if j["params"].get("points") else "cells")) == "points":
            p.pop("cells", None)
            p["points"] = st.sections.marked(s["id"])
        else:
            p.pop("points", None)
            if not j["params"].get("cells"):
                raise HTTPException(409, "в этом расчёте нейроны отмечены человеком, найденных программой нет")
            cells = j["params"]["cells"].split("/")[1]
            if not st.results.matches(cells, s):
                raise HTTPException(409, "исходные нейроны не соответствуют текущему снимку")
            item["depends_on"] = [cells]
    return {**item, "params": p, "extra": {"after": job_id}}


@router.post("/jobs/{job_id}/again", status_code=201)
async def again(request: Request, job_id: str, body: Again, user: dict = Depends(researcher)):
    """Режим А: тот же расчёт на нынешних контуре, повороте, масштабе, возрасте животного и правках атласа."""
    st = request.app.state
    item = await _again_item(st, job_id, body)
    return (await st.queue.call("POST", "/jobs", {"items": [item], "created_by": user["name"]}))[0]


@router.post("/jobs/again/check", dependencies=[Depends(researcher)])
async def check_again(request: Request, body: AgainBatch):
    return [await _again_item(request.app.state, b.job_id, b, check=True) for b in body.items]


@router.post("/jobs/again/batch", status_code=201)
async def again_batch(request: Request, body: AgainBatch, user: dict = Depends(researcher)):
    """Проверить все срезы до отправки единого пакета в очередь."""
    if len({b.job_id for b in body.items}) != len(body.items):
        raise HTTPException(422, "в списке пересчёта повторяется задание")
    st = request.app.state
    items = [await _again_item(st, b.job_id, b) for b in body.items]
    return await st.queue.call("POST", "/jobs", {"items": items, "created_by": user["name"]})


class Borders(BaseModel):
    """Границы пластин на срезе, в пикселях повёрнутого снимка."""
    lines: list[list[tuple[float, float]]] = Field(..., max_length=2000)
    labels: list[tuple[str, float, float]] = Field(..., max_length=1000)
    note: str = Field("", max_length=1000)
    base: Optional[int] = None


async def _edited(request: Request, job_id: str) -> tuple[dict, dict]:
    """Исходный расчёт правки и его срез."""
    st = request.app.state
    j = await st.queue.call("GET", f"/jobs/{_id(job_id)}")
    if j["state"] != "done" or not j["type"].startswith("section."):
        raise HTTPException(409, "границы можно править только на готовой карте")
    if (first := st.results.base(j)) != j["id"]:
        j = await st.queue.call("GET", f"/jobs/{first}")
    s = st.sections.get(j["section"])
    if not st.results.matches(j["id"], s):
        raise HTTPException(409, "карта не соответствует текущему снимку")
    if (j.get("result") or {}).get("refused"):
        raise HTTPException(409, "нет карты для правки: сначала исправьте исходные данные")
    return j, s


def _shown(made: dict) -> dict:
    color = lambda n: report.COLORS.get(n, "#888888")
    return {"problems": made["problems"], "spots": made["spots"], "changed": made["changed"], "manual_share": made["manual_share"],
            "regions": [{"name": r["name"], "color": color(r["name"]), "title": report.FULL.get(r["name"], ""), "origin": r["origin"], "polygon": np.round(np.array(r["polygon"].exterior.coords), 1).tolist()}
                        for r in sorted(made["regions"], key=lambda r: -r["polygon"].area)]}


def _named(labels: list) -> list:
    if wrong := {n for n, *_ in labels} - set(ORDER):
        raise HTTPException(422, f"неизвестное имя области: {', '.join(sorted(wrong))}")
    return labels


@router.get("/jobs/{job_id}/borders", dependencies=[Depends(observer)])
async def borders(request: Request, job_id: str):
    """Режим Б: линии и подписи для правки. Прежняя правка другого расчёта сама не применяется, её можно перенести."""
    st = request.app.state
    first, s = await _edited(request, job_id)
    base = await run_in_threadpool(st.results.borders, first["id"])
    turns = first["params"].get("quarter_turns", 0)
    start, saved = section_edit.drawing(base), st.sections.annotation(s["id"], "borders")
    own = saved if saved and saved["job"] == first["id"] else None
    other = None
    if saved and not own:
        w, h = (s["width"], s["height"]) if saved["quarter_turns"] % 2 == 0 else (s["height"], s["width"])
        move = lambda q: rotate(q, turns - saved["quarter_turns"], w, h)
        other = {"lines": [move(q) for q in saved["lines"]], "labels": [[n, *move([[x, y]])[0]] for n, x, y in saved["labels"]], "author": saved["author"], "updated_at": saved["updated_at"]}
    d = {"lines": own["lines"], "labels": own["labels"]} if own else start
    made = await run_in_threadpool(section_edit.build, base, d["lines"], d["labels"])
    return {**d, **_shown(made), "job": first["id"], "section": s["id"], "start": start, "other": other, "revision": (saved or {}).get("revision", 0), "author": (own or {}).get("author"), "updated_at": (own or {}).get("updated_at"),
            "quarter_turns": turns, "width": s["height"] if turns % 2 else s["width"], "height": s["width"] if turns % 2 else s["height"], "outline": [np.round(np.array(h.outline.exterior.coords), 1).tolist() for h in base.halves],
            "names": [{"name": n, "color": report.COLORS.get(n, "#888888"), "title": report.FULL.get(n, "")} for n in ORDER]}


@router.post("/jobs/{job_id}/borders/check", dependencies=[Depends(observer)])
async def check_borders(request: Request, job_id: str, body: Borders):
    first, _ = await _edited(request, job_id)
    base = await run_in_threadpool(request.app.state.results.borders, first["id"])
    return _shown(await run_in_threadpool(section_edit.build, base, body.lines, _named(body.labels)))


@router.put("/jobs/{job_id}/borders")
async def save_borders(request: Request, job_id: str, body: Borders, compute: bool = False, user: dict = Depends(researcher)):
    """Сохраняет правку и, если попросили, ставит пересчёт областей, площадей и нейронов."""
    st = request.app.state
    first, s = await _edited(request, job_id)
    if compute:
        made = await run_in_threadpool(section_edit.build, await run_in_threadpool(st.results.borders, first["id"]), body.lines, _named(body.labels))
        if made["problems"]:
            raise HTTPException(422, "границы не собираются в области: " + "; ".join(made["problems"][:5]))
        if not made["changed"]:
            raise HTTPException(422, "границы не отличаются от найденных программой: пересчитывать нечего")
    data = {**body.model_dump(mode="json", exclude={"base"}), "job": first["id"], "quarter_turns": first["params"].get("quarter_turns", 0)}
    saved = st.sections.save_annotation(s["id"], "borders", data, user["name"], body.base)
    job = (await st.queue.call("POST", "/jobs", {"items": [st.results.with_borders(first, s)], "created_by": user["name"]}))[0] if compute else None
    return {"revision": saved["revision"], "author": saved["author"], "updated_at": saved["updated_at"], "job": job}


@router.get("/jobs/{job_id}/map", dependencies=[Depends(observer)])
async def result_map(request: Request, job_id: str):
    """Области, контуры и нейроны результата для просмотра на снимке."""
    st = request.app.state
    j = await st.queue.call("GET", f"/jobs/{_id(job_id)}")
    p = _folder(request, job_id) / "result.json"
    if not j["type"].startswith("section.") or not p.is_file():
        raise HTTPException(404, "у этого расчёта нет карты")
    s = st.sections.get(j["section"])
    if not await run_in_threadpool(st.results.matches, job_id, s):
        raise HTTPException(409, "связь карты со снимком не подтверждена: сохранённый отчёт доступен в истории")
    data = await run_in_threadpool(view.read, p.parent, p.stat().st_mtime, s["width"], s["height"])
    base = st.results.frozen(st.results.base(j))
    source = None
    if base and base[0]["type"] == "section.neurons":
        source = "cells" if base[0]["params"].get("cells") else "points"
    return {**data, "cell_source": source}


@router.get("/jobs/{job_id}/figure.svg", dependencies=[Depends(observer)])
async def drawn(request: Request, job_id: str, width_mm: float = Query(170, ge=30, le=400), lang: Literal["ru", "en"] = "ru", crop: Literal["gray", "cord"] = "gray", photo: bool = True, fill: bool = True,
                names: bool = True, cells: bool = True, legend: bool = True, scale: bool = True):
    """Рисунок для статьи. Линии и подписи — векторные, их можно править в любом редакторе."""
    st = request.app.state
    m = await result_map(request, job_id)
    if m["level"]["refused"]:
        raise HTTPException(409, "расчёт отклонён, рисунок карты недоступен")
    s = st.sections.get((await st.queue.call("GET", f"/jobs/{job_id}"))["section"])
    mine = s["conclusion"] and s["conclusion"]["job"] == job_id
    level = s["conclusion"]["level"] if mine else None
    if reason := await run_in_threadpool(st.results.exclusion, job_id, s, level):
        raise HTTPException(409, reason)

    def make() -> str:
        img = turned(io.imread(st.workspace / s["image"]), m["quarter_turns"]) if photo else None
        return figure.build(m, img, __version__, s["conclusion"]["level"] if mine else "", width_mm, lang, crop, photo, fill, names, cells, legend, scale)
    return Response(await run_in_threadpool(make), media_type="image/svg+xml", headers={"Content-Security-Policy": REPORT_CSP})


@router.get("/jobs/{job_id}/doubt.png", dependencies=[Depends(observer)])
def doubt(request: Request, job_id: str, limit: float = Query(0.7, ge=0, le=1)):
    p = _folder(request, job_id) / "agreement.tif"
    if not p.is_file():
        raise HTTPException(404, "у этого расчёта нет слоя сомнительных мест")
    return Response(view.doubt(p.parent, p.stat().st_mtime, round(limit, 3)), media_type="image/png", headers={"Cache-Control": "private, max-age=86400"})


@router.get("/compare/{a}/{b}", dependencies=[Depends(observer)])
def compare(request: Request, a: str, b: str):
    """Чем отличаются два расчёта: входы, параметры, уровень, области."""
    return request.app.state.results.compare(_id(a), _id(b))


@router.delete("/jobs/{job_id}", status_code=204)
async def delete(request: Request, job_id: str, user: dict = Depends(researcher)):
    st = request.app.state
    await _own(request, job_id, user)
    async with st.conclusion_lock:
        j = await st.queue.call("GET", f"/jobs/{job_id}")

        def check_unused():
            with st.sections.lock:
                s = next((q for q in st.sections.all() if q["id"] == j["section"]), None)
                if (s and s["conclusion"] and s["conclusion"]["job"] == job_id) or st.sections.trashed_conclusion(job_id):
                    raise HTTPException(409, "эта карта принята: сначала отзовите заключение по срезу")

        await run_in_threadpool(check_unused)
        await st.queue.call("DELETE", f"/jobs/{job_id}")


@router.get("/jobs/{job_id}/log", dependencies=[Depends(observer)])
async def log(request: Request, job_id: str, attempt: Optional[int] = None, offset: int = 0):
    return await request.app.state.queue.call("GET", f"/jobs/{_id(job_id)}/log", params={"offset": offset, **({"attempt": attempt} if attempt else {})})


@router.get("/jobs/{job_id}/log/file", dependencies=[Depends(observer)])
async def log_file(request: Request, job_id: str, attempt: Optional[int] = None):
    """Журнал расчёта целиком, файлом."""
    j = await request.app.state.queue.call("GET", f"/jobs/{_id(job_id)}")
    p = request.app.state.workspace / "state" / "logs" / f"{job_id}.{attempt or j['attempt']}.log"
    return attached(p.read_bytes() if p.exists() else b"", f"spinalatlas-job-{j['seq']}.log")


def _folder(request: Request, job_id: str) -> Path:
    p = request.app.state.workspace / "runs" / _id(job_id)
    if not p.is_dir():
        raise HTTPException(404, "у задачи нет результата")
    return p


@router.get("/jobs/{job_id}/files", dependencies=[Depends(observer)])
def files(request: Request, job_id: str):
    root = _folder(request, job_id)
    return [{"path": p.relative_to(root).as_posix(), "size": p.stat().st_size} for p in sorted(root.rglob("*")) if p.is_file()]


@router.get("/jobs/{job_id}/files/{path:path}", dependencies=[Depends(observer)])
def file(request: Request, job_id: str, path: str, download: bool = False):
    p = inside(_folder(request, job_id), path)
    if not p.is_file():
        raise HTTPException(404, "нет такого файла")
    kind = TYPES.get(p.suffix.lower(), "application/octet-stream")
    headers = {"Content-Security-Policy": REPORT_CSP, "X-Frame-Options": "SAMEORIGIN"} if p.suffix == ".html" else {}
    return FileResponse(p, media_type=kind, headers=headers, filename=p.name if download or kind == "application/octet-stream" else None)


@router.get("/jobs/{job_id}/archive", dependencies=[Depends(observer)])
async def archive(request: Request, job_id: str):
    from ..archive_files import write_member

    root = _folder(request, job_id)

    def pack() -> Path:
        folder = request.app.state.workspace / "state" / "uploads"
        folder.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=folder, suffix=".zip", delete=False) as t:
            path = Path(t.name)
        try:
            with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
                for p in sorted(root.rglob("*")):
                    if p.is_file():
                        write_member(z, p, p.relative_to(root).as_posix())
            return path
        except BaseException:
            path.unlink(missing_ok=True)
            raise
    z = await run_in_threadpool(pack)
    return FileResponse(z, filename=f"spinalatlas-{job_id}.zip", media_type="application/zip", background=BackgroundTask(z.unlink, missing_ok=True))


@lru_cache(1)
def _reference() -> dict:
    """Что эти проверки показали у разработчиков: на другом компьютере числа должны быть те же."""
    return json.loads((RESOURCES / "reference.json").read_text(encoding="utf-8"))


def _same(a, b) -> bool:
    if isinstance(a, (list, tuple)) and isinstance(b, (list, tuple)):
        return len(a) == len(b) and all(map(_same, a, b))
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        return abs(a - b) <= max(1e-6, 1e-3 * abs(b))
    return a == b


def _differs(name: str, rows: list[dict]) -> list[str] | None:
    """Показатели, которые разошлись с эталоном. None — эталона для этой проверки нет."""
    want = _reference().get(name)
    got = {r["name"]: r["value"] for r in rows}
    return None if want is None else sorted(k for k, v in want.items() if k not in got or not _same(got[k], v))


@router.get("/checks", dependencies=[Depends(observer)])
async def checks(request: Request):
    """Проверки качества и последний результат каждой."""
    st = request.app.state
    done = await st.queue.call("GET", "/jobs", params={"type": "check.run", "limit": 500})
    out = []
    for name, c in evals.CHECKS.items():
        mine = [j for j in done if j["params"]["check"] == name]
        last = next((j for j in mine if j["state"] == "done"), None)
        rows = None
        if last:
            try:
                rows = json.loads((st.workspace / "runs" / last["id"] / "check.json").read_text(encoding="utf-8"))
            except (OSError, ValueError):
                pass
        with use_workspace(st.workspace):
            ready = evals.available(name)
        out.append({"name": name, "title": c.title, "about": c.about, "needs": c.needs, "ready": ready, "last": rows and {**rows, "job": last["id"], "finished_at": last["finished_at"], "differs": _differs(name, rows["rows"])}, "reference": name in _reference(),
                    "active": next((j["id"] for j in mine if j["state"] in ("queued", "running", "waiting")), None)})
    return out


@router.post("/checks/{name}", status_code=201)
async def run_check(request: Request, name: str, user: dict = Depends(researcher)):
    if name not in evals.CHECKS:
        raise HTTPException(404, "нет такой проверки")
    item = {"type": "check.run", "title": f"Проверка: {evals.CHECKS[name].title}", "params": {"check": name}}
    return (await request.app.state.queue.call("POST", "/jobs", {"items": [item], "created_by": user["name"]}))[0]


__all__ = ["router", "QueueError"]
