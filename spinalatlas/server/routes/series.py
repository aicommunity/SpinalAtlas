"""Серия срезов, итоги проекта, сравнение животных и выгрузка проекта одним архивом."""
from __future__ import annotations

import json
import re
import tempfile
import zipfile
from pathlib import Path
from typing import Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from starlette.background import BackgroundTask

from ...core import series, summary
from ...core.regions import A1, ORDER
from ...core.segments import SEGMENTS
from ...tasks.builtin import Segment
from ..access import observer, researcher
from .projects import _sections, _work

router = APIRouter()


class Order(BaseModel):
    """Срезы от ростральных к каудальным. Не названные в серию не входят."""
    order: list[str] = Field(..., max_length=5000)
    base: Optional[int] = None


def _result(st, job: str) -> dict | None:
    try:
        return json.loads((st.results.folder(job) / "result.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


@router.get("/projects/{pid}/series", dependencies=[Depends(observer)])
async def get_series(request: Request, pid: str):
    """Порядок срезов и уровни, определённые вместе. Считается сразу, ничего не меняет."""
    st = request.app.state
    st.projects.get(pid)
    mine = {s["id"]: s for s in await run_in_threadpool(_sections, request, await _work(request)) if s["project"] == pid}
    saved = st.projects.series(pid)
    order = [i for i in saved["order"] if i in mine]

    def compute() -> list[dict]:
        rows, known = [], []
        for i in order:
            s = mine[i]
            # Уровень берётся из последнего расчёта, а не из принятого: заключение человека показано рядом
            job = s["work"] and s["work"]["done"] and s["work"]["done"]["id"]
            r = _result(st, job) if job else None
            row = {"section": i, "name": s["name"], "stain": s["stain"], "job": job, "accepted": s["conclusion"] and s["conclusion"]["level"], "stale": bool(s["work"] and s["work"]["done"] and s["work"]["done"].get("stale")),
                   "open": bool(s["work"] and s["work"]["open"]), "refused": bool(r and r["level"]["refused"]), "limit": r and r["level"].get("limit"), "joint": None}
            rows.append(row)
            if r:
                known.append((row, r["level"]["positions"]))
        for (row, _), q in zip(known, series.together([p for _, p in known])):
            row |= q
        return rows
    rows = await run_in_threadpool(compute)
    return {"revision": saved.get("revision", 0), "author": saved.get("author"), "updated_at": saved.get("updated_at"), "enough": series.ENOUGH, "segments": SEGMENTS, "rows": rows,
            "outside": [{"section": i, "name": s["name"], "level": s["conclusion"]["level"] if s["conclusion"] else ((s["work"] or {}).get("done") or {}).get("result", {}).get("level") if s["work"] else None} for i, s in mine.items() if i not in order]}


@router.put("/projects/{pid}/series")
def put_series(request: Request, pid: str, body: Order, user: dict = Depends(researcher)):
    st = request.app.state
    mine = {s["id"] for s in st.sections.all() if s["project"] == pid}
    if len(set(body.order)) != len(body.order) or set(body.order) - mine:
        raise HTTPException(422, "в порядке должны быть срезы этого проекта, каждый один раз")
    return st.projects.save_series(pid, body.order, user["name"], body.base)


def _accepted(st, project: dict) -> list[dict]:
    """Принятые результаты проекта в порядке серии; срезы вне серии — после неё, по уровню."""
    order = {i: n + 1 for n, i in enumerate(st.projects.series(project["id"])["order"])}
    edits, out = st.results.edits(), []
    for s in st.sections.all():
        c = s["conclusion"]
        if s["project"] != project["id"] or not c:
            continue
        r = _result(st, c["job"])
        if r is None:
            continue
        got = st.results.frozen(c["job"])
        out.append({"section": s["id"], "name": s["name"], "project": project["name"], "animal": project["animal"], "animal_group": project["group"], "stain": s["stain"], "order": order.get(s["id"]), "level": c["level"], "note": c["note"],
                    "author": c["author"], "job": c["job"], "build": got[0]["program"]["build"] if got else "", "stale": bool(st.results.stale(c["job"], s, edits)), "scaled": r.get("gray_mm2") is not None,
                    "gray_mm2": r.get("gray_mm2"), "neurons": r.get("inside"), "manual_share": (r.get("manual") or {}).get("share"), "regions": summary.regions(r)})
    return sorted(out, key=lambda s: (s["order"] is None, s["order"] or 0, SEGMENTS.index(s["level"]), s["name"]))


@router.get("/projects/{pid}/summary", dependencies=[Depends(observer)])
def get_summary(request: Request, pid: str):
    st = request.app.state
    p = st.projects.get(pid)
    rows = _accepted(st, p)
    seen = {r["region"] for s in rows for r in s["regions"]}
    return {"rows": rows, "regions": [r for r in ORDER if r in seen], "all": sum(s["project"] == pid for s in st.sections.all()), "metrics": summary.METRICS}


def _csv(text: str, name: str) -> Response:
    from urllib.parse import quote
    return Response(text, media_type="text/csv; charset=utf-8", headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(name)}"})


@router.get("/projects/{pid}/summary.csv", dependencies=[Depends(observer)])
def summary_csv(request: Request, pid: str):
    st = request.app.state
    p = st.projects.get(pid)
    return _csv(summary.table(_accepted(st, p)), f"{_safe(p['name'])}.csv")


def _safe(name: str) -> str:
    return re.sub(r'[\\/:*?"<>|\x00-\x1f]+', "_", name).strip(" .") or "проект"


@router.get("/animals", dependencies=[Depends(observer)])
def animals(request: Request, project: list[str] = Query([], max_length=200), metric: Literal["density", "neurons", "area_mm2", "share"] = "density", grouped: bool = True,
            level_from: Optional[Segment] = None, level_to: Optional[Segment] = None, stain: Literal["", "myelin", "neun"] = ""):
    """Одно число на животное и область. Срезы одного животного не независимы, поэтому поодиночке они не сравниваются."""
    st = request.app.state
    chosen = [p for p in st.projects.all() if not project or p["id"] in project]
    out = []
    for p in reversed(chosen):
        rows = [s for s in _accepted(st, p) if not stain or s["stain"] == stain]
        values = summary.animal(rows, metric, level_from, level_to, grouped)
        out.append({"project": p["id"], "name": p["name"], "animal": p["animal"], "group": p["group"], "accepted": len(rows), "used": max((v["sections"] for v in values.values()), default=0),
                    "no_scale": sum(not s["scaled"] for s in rows), "stale": sum(s["stale"] for s in rows), "values": values})
    names = list(dict.fromkeys(A1.values())) if grouped else ORDER
    return {"metric": metric, "title": summary.METRICS[metric], "regions": [n for n in names if any(n in a["values"] for a in out)], "animals": out}


@router.get("/projects/{pid}/archive", dependencies=[Depends(observer)])
async def archive(request: Request, pid: str):
    """Снимки, разметка со всей историей, принятые результаты, таблица и порядок серии."""
    st = request.app.state
    p = st.projects.get(pid)

    def pack() -> Path:
        folder = st.workspace / "state" / "uploads"
        folder.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=folder, suffix=".zip", delete=False) as t:
            with zipfile.ZipFile(t, "w", zipfile.ZIP_DEFLATED) as z:
                def add(root: Path, at: str) -> None:
                    for f in sorted(root.rglob("*")) if root.is_dir() else []:
                        if f.is_file():
                            z.write(f, f"{at}/{f.relative_to(root).as_posix()}", zipfile.ZIP_STORED if f.suffix.lower() in (".jpg", ".jpeg", ".png", ".npz") else None)
                add(st.projects.root / pid, "проект")
                rows = _accepted(st, p)
                z.writestr("итоги.csv", summary.table(rows))
                used = {s["section"]: s for s in rows}
                for s in (q for q in st.sections.all() if q["project"] == pid):
                    at = f"срезы/{_safe(s['name'])} ({s['id']})"
                    add(st.sections.root / s["id"], f"{at}/снимок")
                    add(st.workspace / "annotations" / s["id"], f"{at}/разметка")
                    if s["id"] in used:
                        add(st.results.folder(used[s["id"]]["job"]), f"{at}/принятый результат")
            return Path(t.name)
    z = await run_in_threadpool(pack)
    return FileResponse(z, filename=f"{_safe(p['name'])}.zip", media_type="application/zip", background=BackgroundTask(z.unlink, missing_ok=True))
