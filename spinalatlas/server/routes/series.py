"""Серия срезов, итоги проекта, сравнение животных."""
from __future__ import annotations

import json
import re
from typing import Annotated, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel, Field

from ...core import series, series_research, summary
from ...core.regions import A1, ORDER
from ...core.segments import SEGMENTS
from ...tasks.builtin import Segment
from ..access import observer, researcher
from ..projects import NO_ANIMAL, series_distances
from .projects import _sections, _work

router = APIRouter()


class Order(BaseModel):
    """Срезы от ростральных к каудальным. Не названные в серию не входят."""
    order: list[str] = Field(..., max_length=5000)
    base: Optional[int] = None
    distance_mm: dict[str, Annotated[float, Field(strict=True, ge=0, allow_inf_nan=False)]] | None = Field(None, max_length=5000)


def _result(st, job: str) -> dict | None:
    try:
        return json.loads((st.results.folder(job) / "result.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _observation(row: dict, result: dict | None, distance_mm: dict, project: dict, scale: float | None) -> tuple | None:
    """A missing or rejected measurement leaves a physical gap in the sequence."""
    reason = ""
    note = (result or {}).get("level", {}).get("research")
    if row["section"] not in distance_mm:
        reason = "Не указано расстояние."
    elif row.get("excluded") or row["refused"] or row["stale"]:
        reason = row.get("excluded") or "Нет пригодного расчёта."
    elif project.get("age_group") == "young" or row["stain"] != "myelin":
        reason = "Метод рассчитан на миелин у взрослых кошек."
    elif project["name"] == NO_ANIMAL and not project.get("animal"):
        reason = "Объедините срезы одного животного в отдельном проекте."
    elif not scale:
        reason = "Неизвестен масштаб снимка."
    elif isinstance(note, dict) and "ambiguous_orientation" in (note.get("reasons") or []):
        reason = "Направление неоднозначно. Проверьте дорсальную сторону."
    elif isinstance(note, dict) and note.get("status") in ("refused", "unavailable"):
        reason = note.get("message") or "Исследовательская оценка среза недоступна."
    elif not result or not result.get("series_evidence"):
        reason = "Нет измерений для серии. Проверьте срез и пересчитайте карту."
    elif not isinstance(note, dict) or note.get("status") not in ("research_only", "review"):
        reason = "Исследовательская оценка среза недоступна."
    else:
        try:
            return series_research.observation(result["series_evidence"], scale)
        except (KeyError, TypeError, ArithmeticError, ValueError):
            reason = "Проверьте измерения и пересчитайте карту."
    row["research"] = {"status": "unavailable", "reason": reason}
    return None


def _suggest(rows: list[dict], distance_mm: dict, project: dict, usable: list[tuple]) -> None:
    if not usable:
        return
    message = ""
    locations = [distance_mm[r["section"]] for r in rows if r["section"] in distance_mm]
    if any(b <= a for a, b in zip(locations, locations[1:])):
        message = "Проверьте порядок и расстояния. Они должны возрастать от головы к хвосту."
    elif len(usable) < 2:
        message = "Для совместного расчёта нужны минимум два пригодных среза с расстояниями."
    elif any(r.get("conflict") for r in rows):
        message = "Устраните противоречие в порядке срезов."
    else:
        try:
            guesses = series_research.estimate([distance_mm[r["section"]] for r, _, _ in usable], [obs for _, obs, _ in usable])
        except (ValueError, ArithmeticError, OSError):
            message = "Не удалось сопоставить измерения с атласом. Проверьте расстояния и масштаб."
    if message:
        for row, _, _ in usable:
            row["research"] = {"status": "unavailable", "reason": message}
        return
    for (row, _, review), guess in zip(usable, guesses):
        row["research"] = guess
        if len(usable) < len(rows):
            guess["warnings"].append("В расчёт вошли только срезы с проверенными измерениями и расстояниями.")
        if project.get("age_group") != "adult":
            guess["warnings"].append("Взрослый возраст животного не подтверждён.")
        if review:
            guess["warnings"].append("Одиночная оценка требует проверки.")
        if row.get("limit") or row.get("position_override"):
            guess["warnings"].append("Гипотезы рассчитаны без ограничения по протоколу. Заданные границы или позиция карты сохраняются.")


@router.get("/projects/{pid}/series", dependencies=[Depends(observer)])
async def get_series(request: Request, pid: str):
    """Порядок срезов и уровни, определённые вместе. Считается сразу, ничего не меняет."""
    st = request.app.state
    project = st.projects.get(pid)
    mine = {s["id"]: s for s in await run_in_threadpool(_sections, request, await _work(request)) if s["project"] == pid}
    saved = st.projects.series(pid)
    order = [i for i in saved["order"] if i in mine]
    distance_mm = series_distances(saved, {i: mine[i]["uid"] for i in order})

    def compute() -> list[dict]:
        rows, known, usable = [], [], []
        for i in order:
            s = mine[i]
            # Уровень берётся из последнего расчёта, а не из принятого: заключение человека показано рядом
            job = s["work"] and s["work"]["done"] and s["work"]["done"]["id"]
            r = _result(st, job) if job else None
            row = {"section": i, "name": s["name"], "stain": s["stain"], "job": job, "accepted": s["conclusion"]["level"] if s["conclusion"] and not s["conclusion"]["excluded"] else None, "stale": bool(s["work"] and s["work"]["done"] and s["work"]["done"].get("stale")),
                   "open": bool(s["work"] and s["work"]["open"]), "refused": bool(r and r["level"]["refused"]), "limit": r and r["level"].get("limit"), "joint": None}
            rows.append(row)
            reason = st.results.exclusion(job, s) if job else ""
            if reason:
                row["excluded"] = reason
            elif r and r.get("level", {}).get("positions"):
                known.append((row, r["level"]["positions"]))
            obs = _observation(row, r, distance_mm, project, s.get("um_per_px"))
            if obs is not None:
                row["position_override"] = bool(r.get("position"))
                usable.append((row, obs, r["level"]["research"]["status"] == "review"))
        try:
            path = series.together([p for _, p in known])
        except ValueError as e:
            for row, _ in known:
                row["conflict"] = str(e)
        else:
            for (row, _), q in zip(known, path):
                row |= q
        _suggest(rows, distance_mm, project, usable)
        return rows
    rows = await run_in_threadpool(compute)
    return {"revision": saved.get("revision", 0), "author": saved.get("author"), "updated_at": saved.get("updated_at"), "enough": series.ENOUGH, "segments": SEGMENTS, "rows": rows,
            "distance_mm": distance_mm,
            "conflict": next((row["conflict"] for row in rows if row.get("conflict")), None),
            "outside": [{"section": i, "name": s["name"], "level": s["conclusion"]["level"] if s["conclusion"] and not s["conclusion"]["excluded"] else None} for i, s in mine.items() if i not in order]}


@router.put("/projects/{pid}/series")
def put_series(request: Request, pid: str, body: Order, user: dict = Depends(researcher)):
    st = request.app.state
    distances = None
    if body.distance_mm is not None:
        if set(body.distance_mm) - set(body.order):
            raise HTTPException(422, "расстояния можно задать только для срезов серии")
        distances = {i: round(body.distance_mm[i], 4) for i in body.order if i in body.distance_mm}
        positions = list(distances.values())
        if any(b <= a for a, b in zip(positions, positions[1:])):
            raise HTTPException(422, "расстояния должны возрастать от головы к хвосту с точностью 0,0001 мм")
    # Prevent a concurrent move or replacement between checking membership and binding the UID.
    with st.sections.lock:
        mine = {s["id"]: s["uid"] for s in st.sections.all() if s["project"] == pid}
        if len(set(body.order)) != len(body.order) or set(body.order) - mine.keys():
            raise HTTPException(422, "в порядке должны быть срезы этого проекта, каждый один раз")
        return st.projects.save_series(pid, body.order, user["name"], body.base, distance_mm=distances, uids=mine)


def _accepted(st, project: dict, excluded: list[dict] | None = None) -> list[dict]:
    """Принятые результаты проекта в порядке серии; срезы вне серии — после неё, по уровню."""
    order = {i: n + 1 for n, i in enumerate(st.projects.series(project["id"])["order"])}
    edits, out = st.results.edits(), []
    for s in st.sections.all():
        c = s["conclusion"]
        if s["project"] != project["id"] or not c:
            continue
        if reason := st.results.exclusion(c["job"], s, c.get("level"), edits):
            if excluded is not None:
                excluded.append({"section": s["id"], "name": s["name"], "job": c["job"], "stain": s["stain"], "reason": reason})
            continue
        r = _result(st, c["job"])
        if r is None:
            continue
        got = st.results.frozen(c["job"])
        original = got[0]
        if original["type"] == "section.borders":
            original = st.results.frozen(original["params"]["base"])[0]
        out.append({"project_uid": project["uid"], "section_uid": s["uid"], "image_sha256": s["sha256"],
                    "atlas_sha256": original["resources"]["atlas"], "source_snapshot": c.get("source_snapshot"), "conclusion_revision": c["revision"],
                    "age_source": original["age_source"], "age_group": original["params"].get("age_group"), "section_unassigned_area_share": r.get("unassigned_area_share"),
                    "section": s["id"], "name": s["name"], "project": project["name"], "animal": project["animal"], "animal_group": project["group"], "stain": s["stain"], "order": order.get(s["id"]), "level": c["level"], "note": c["note"],
                    "author": c["author"], "job": c["job"], "build": got[0]["program"]["build"] if got else "", "stale": False, "scaled": r.get("gray_mm2") is not None,
                    "gray_mm2": r.get("gray_mm2"), "neurons": r.get("inside"), "assigned": r.get("assigned"), "unassigned": r.get("unassigned"), "outside": r.get("outside"),
                    "manual_share": (r.get("manual") or {}).get("share"), "regions": summary.regions(r)})
    return sorted(out, key=lambda s: (s["order"] is None, s["order"] or 0, SEGMENTS.index(s["level"]), s["name"]))


@router.get("/projects/{pid}/summary", dependencies=[Depends(observer)])
def get_summary(request: Request, pid: str):
    st = request.app.state
    p = st.projects.get(pid)
    excluded = []
    rows = _accepted(st, p, excluded)
    seen = {r["region"] for s in rows for r in s["regions"]}
    return {"rows": rows, "excluded": excluded, "regions": [r for r in ORDER if r in seen], "all": sum(s["project"] == pid for s in st.sections.all()), "metrics": summary.METRICS}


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
        excluded = []
        rows = [s for s in _accepted(st, p, excluded) if not stain or s["stain"] == stain]
        excluded = [s for s in excluded if not stain or s["stain"] == stain]
        values = summary.animal(rows, metric, level_from, level_to, grouped)
        out.append({"project": p["id"], "name": p["name"], "animal": p["animal"], "group": p["group"], "accepted": len(rows), "used": max((v["sections"] for v in values.values()), default=0),
                    "no_scale": sum(not s["scaled"] for s in rows), "stale": len(excluded), "excluded": excluded, "values": values})
    names = list(dict.fromkeys(A1.values())) if grouped else ORDER
    return {"metric": metric, "title": summary.METRICS[metric], "regions": [n for n in names if any(n in a["values"] for a in out)], "animals": out}
