"""Серия срезов, итоги проекта, сравнение животных."""
from __future__ import annotations

import json
import re
import tempfile
import zipfile
from pathlib import Path
from typing import Annotated, Literal, Optional
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from starlette.background import BackgroundTask

from ... import __version__
from ...core import figure, io, project_report, sequence, series, series_research, summary
from ...core.pipeline import turned
from ...core.regions import A1, ORDER
from ...core.segments import SEGMENTS
from ...tasks.builtin import Segment
from .. import view
from ..access import observer, researcher
from ..projects import NO_ANIMAL, series_distances
from ..sources import pool_table
from .jobs import REPORT_CSP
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


def _is_v2_result(result: dict | None) -> bool:
    if not isinstance(result, dict):
        return False
    ev = result.get("series_evidence")
    note = (result.get("level") or {}).get("research")
    return (isinstance(ev, dict) and ev.get("version") == 2) or (isinstance(note, dict) and note.get("version") == 4)


def _observation(row: dict, result: dict | None, distance_mm: dict, project: dict, scale: float | None) -> tuple | None:
    """Извлекает наблюдение для расчёта по расстояниям (поддерживает v2/v4, NeuN, котят и legacy v1)."""
    reason = ""
    note = (result or {}).get("level", {}).get("research")
    ev = (result or {}).get("series_evidence")
    has_v2_ev = isinstance(ev, dict) and ev.get("version") == 2 and bool(ev.get("profile"))
    has_v4 = isinstance(note, dict) and note.get("version") == 4 and bool(note.get("segment"))
    is_v2 = _is_v2_result(result) or row["stain"] == "neun" or project.get("age_group") == "young"
    if row["section"] not in distance_mm:
        reason = "Не указано расстояние."
    elif row.get("stale"):
        reason = "Нет пригодного расчёта."
    elif row.get("excluded") and not (is_v2 and row["refused"] and (has_v4 or has_v2_ev)):
        reason = row.get("excluded") or "Нет пригодного расчёта."
    elif row["refused"] and not (is_v2 and (has_v4 or has_v2_ev)):
        reason = "Нет пригодного расчёта."
    elif project["name"] == NO_ANIMAL and not project.get("animal"):
        reason = "Объедините срезы одного животного в отдельном проекте."
    elif isinstance(note, dict) and "ambiguous_orientation" in (note.get("reasons") or []):
        reason = "Направление неоднозначно. Проверьте дорсальную сторону."
    elif isinstance(note, dict) and note.get("status") in ("refused", "unavailable"):
        reason = note.get("message") or "Исследовательская оценка среза недоступна."
    elif not is_v2:
        # Legacy v1 (0.0.2): прежний жёсткий допуск (миелин взрослой кошки с series_evidence v1)
        if project.get("age_group") == "young" or row["stain"] != "myelin":
            reason = "Метод рассчитан на миелин у взрослых кошек."
        elif not scale:
            reason = "Неизвестен масштаб снимка."
        elif not result or not result.get("series_evidence"):
            reason = "Нет измерений для серии. Проверьте срез и пересчитайте карту."
        elif not isinstance(note, dict) or note.get("status") not in ("research_only", "review"):
            reason = "Исследовательская оценка среза недоступна."
        else:
            try:
                return ("v1", series_research.observation(result["series_evidence"], scale),
                        sequence.extract_observation(result, scale, stain=row["stain"], age_group=project.get("age_group", "")))
            except (KeyError, TypeError, ArithmeticError, ValueError):
                reason = "Проверьте измерения и пересчитайте карту."
    else:
        obs = sequence.extract_observation(result, scale, stain=row["stain"], age_group=project.get("age_group", ""))
        if obs is None:
            reason = "Нет измерений для серии. Проверьте срез и пересчитайте карту."
        else:
            return ("v2", None, obs)
    row["research"] = {"status": "unavailable", "reason": reason}
    row["sequence"] = {"status": "unavailable", "mode": "distance", "reason": reason}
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
    if message:
        for row, _, _ in usable:
            row["research"] = {"status": "unavailable", "reason": message}
            row["sequence"] = {"status": "unavailable", "mode": "distance", "reason": message}
        return

    dists = [distance_mm[r["section"]] for r, _, _ in usable]
    all_legacy = all(tag == "v1" for _, (tag, _, _), _ in usable)
    seq_obs = [obs for _, (_, _, obs), _ in usable if obs is not None]
    seq_guesses: list[dict] | None = None
    if len(seq_obs) == len(usable):
        try:
            seq_guesses = sequence.decode_distance(dists, seq_obs, age_group=project.get("age_group", ""), age_days=project.get("age_days"))
        except (ValueError, ArithmeticError, OSError):
            seq_guesses = None

    legacy_guesses = None
    if all_legacy:
        try:
            legacy_guesses = series_research.estimate(dists, [leg for _, (_, leg, _), _ in usable])
        except (ValueError, ArithmeticError, OSError):
            legacy_guesses = None

    if seq_guesses is None and legacy_guesses is None:
        msg = "Не удалось сопоставить измерения с атласом. Проверьте расстояния и масштаб."
        for row, _, _ in usable:
            row["research"] = {"status": "unavailable", "reason": msg}
            row["sequence"] = {"status": "unavailable", "mode": "distance", "reason": msg}
        return

    for idx, (row, _, review) in enumerate(usable):
        extra_w: list[str] = []
        if len(usable) < len(rows):
            extra_w.append("В расчёт вошли только срезы с проверенными измерениями и расстояниями.")
        if project.get("age_group") not in ("adult", "young"):
            extra_w.append("Взрослый возраст животного не подтверждён.")
        if review:
            extra_w.append("Одиночная оценка требует проверки.")
        if row.get("limit") or row.get("position_override"):
            extra_w.append("Гипотезы рассчитаны без ограничения по протоколу. Заданные границы или позиция карты сохраняются.")

        if seq_guesses is not None:
            sq = seq_guesses[idx]
            sq_w = [*sq["warnings"], *extra_w]
            row["sequence"] = {
                "status": "available", "mode": "distance", "segment": sq["joint"], "interval": sq["interval"],
                "mass_within_1": sq["mass_within_1"], "support": sq["support"], "gap": sq["gap"],
                "warnings": sq_w, "reason": "", "segments": sq["segments"],
            }
            # Для отказанных v4-срезов (например грудных) заполняем сегмент и карту вероятностей прямо из sequence
            if not row.get("joint") and row.get("refused"):
                row["own"] = sq["own"]
                row["joint"] = sq["joint"]
                row["moved"] = sq["moved"]
                row["joint_probability"] = sq["joint_probability"]
                row["interval"] = sq["interval"]
                row["segments"] = sq["segments"]

        if legacy_guesses is not None:
            guess = legacy_guesses[idx]
            guess["warnings"].extend(extra_w)
            row["research"] = guess
        elif seq_guesses is not None:
            sq = row["sequence"]
            row["research"] = {
                "status": "available", "version": 2, "reason": "",
                "segment": sq["segment"], "interval": sq["interval"], "mass_within_1": sq["mass_within_1"],
                "primary": sq["segment"], "sparse": sq["segment"], "multi": sq["segment"],
                "support": sq["support"], "gap": sq["gap"], "warnings": sq["warnings"],
            }


@router.get("/projects/{pid}/series", dependencies=[Depends(observer)])
async def get_series(request: Request, pid: str):
    """Порядок срезов и уровни, определённые вместе. Считается сразу, ничего не меняет."""
    st = request.app.state
    project = st.projects.get(pid)
    mine = {s["id"]: s for s in await run_in_threadpool(_sections, request, await _work(request), pid)}
    saved = st.projects.series(pid)
    order = [i for i in saved["order"] if i in mine]
    distance_mm = series_distances(saved, {i: mine[i]["uid"] for i in order})

    def compute() -> list[dict]:
        rows, known, usable = [], [], []
        edits = st.results.edits()
        for i in order:
            s = mine[i]
            # Уровень берётся из последнего расчёта, а не из принятого: заключение человека показано рядом
            done = s["work"] and s["work"]["done"]
            job = done and done["id"]
            r = _result(st, job) if job else None
            row = {"section": i, "name": s["name"], "stain": s["stain"], "job": job, "accepted": s["conclusion"]["level"] if s["conclusion"] and not s["conclusion"]["excluded"] else None, "stale": bool(done and done.get("stale")),
                   "open": bool(s["work"] and s["work"]["open"]), "refused": bool(r and r["level"]["refused"]), "limit": r and r["level"].get("limit"), "joint": None}
            rows.append(row)
            reason = st.results.exclusion(job, s, edits=edits, stale=done.get("stale")) if job else ""
            if reason:
                row["excluded"] = reason
            elif r and r.get("level", {}).get("positions"):
                known.append((row, r["level"]["positions"]))
            obs = _observation(row, r, distance_mm, project, s.get("um_per_px"))
            if obs is not None:
                row["position_override"] = bool(r.get("position"))
                note = (r or {}).get("level", {}).get("research") or {}
                usable.append((row, obs, note.get("status") == "review"))
        try:
            path = series.together([p for _, p in known])
        except ValueError as e:
            for row, _ in known:
                row["conflict"] = str(e)
        else:
            for (row, _), q in zip(known, path):
                row |= q
        # Единый байесовский расчёт по порядку (добавляет 90 % интервал и работает также для отказанных v4-срезов)
        order_rows: list[tuple[dict, sequence.Observation]] = []
        for row in rows:
            s = mine[row["section"]]
            if row.get("stale") or (row.get("excluded") and not (row["refused"] and row.get("job"))):
                continue
            r = _result(st, row["job"]) if row.get("job") else None
            if row["refused"] and not _is_v2_result(r):
                continue
            obs = sequence.extract_observation(r, s.get("um_per_px"), stain=s["stain"], age_group=project.get("age_group", ""))
            if obs is not None:
                order_rows.append((row, obs))
        if order_rows:
            all_v2_order = all(_is_v2_result(_result(st, row["job"])) for row, _ in order_rows if row.get("job"))
            for (row, _), sq in zip(order_rows, sequence.decode_order([o for _, o in order_rows])):
                row["interval"] = sq["interval"]
                row.setdefault("sequence", {
                    "status": "available", "mode": "order", "segment": sq["joint"], "interval": sq["interval"],
                    "mass_within_1": sq["mass_within_1"], "support": sq["support"], "gap": False,
                    "warnings": sq["warnings"], "reason": "", "segments": sq["segments"],
                })
                # Для v2-серий единый joint и interval берутся из одной модели (joint гарантированно внутри interval).
                # row["own"] остаётся сегментом фактической карты расчёта (для сравнения и кнопки «Пересчитать как …»).
                if all_v2_order and not row.get("conflict"):
                    res_row = _result(st, row["job"]) if row.get("job") else None
                    used_own = None
                    if res_row and not row["refused"]:
                        pos = res_row.get("position")
                        used_own = pos.split("_")[0] if pos else (res_row.get("level") or {}).get("best_segment")
                    actual_own = used_own if row["refused"] is False else None
                    if actual_own is None and not row["refused"]:
                        actual_own = row.get("own")
                    row["own"] = actual_own
                    row["joint"] = sq["joint"]
                    row["moved"] = bool(sq["joint"] and sq["joint"] != actual_own)
                    row["joint_probability"] = sq["joint_probability"]
                    row["segments"] = sq["segments"]
                elif not row.get("joint") and row["refused"]:
                    row["own"] = None
                    row["joint"] = sq["joint"]
                    row["moved"] = bool(sq["joint"])
                    row["joint_probability"] = sq["joint_probability"]
                    row["segments"] = sq["segments"]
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
        mine = {s["id"]: s["uid"] for s in st.sections.by_project(pid)}
        if len(set(body.order)) != len(body.order) or set(body.order) - mine.keys():
            raise HTTPException(422, "в порядке должны быть срезы этого проекта, каждый один раз")
        return st.projects.save_series(pid, body.order, user["name"], body.base, distance_mm=distances, uids=mine)


def _accepted(st, project: dict, excluded: list[dict] | None = None) -> list[dict]:
    """Принятые результаты проекта в порядке серии; срезы вне серии — после неё, по уровню."""
    order = {i: n + 1 for n, i in enumerate(st.projects.series(project["id"])["order"])}
    edits, out = st.results.edits(), []
    for s in st.sections.by_project(project["id"]):
        c = s["conclusion"]
        if not c:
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
    return {"rows": rows, "excluded": excluded, "regions": [r for r in ORDER if r in seen], "all": len(st.sections.by_project(pid)), "metrics": summary.METRICS}


def _csv(text: str, name: str) -> Response:
    return Response(text, media_type="text/csv; charset=utf-8", headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(name)}"})


@router.get("/projects/{pid}/summary.csv", dependencies=[Depends(observer)])
def summary_csv(request: Request, pid: str):
    st = request.app.state
    p = st.projects.get(pid)
    return _csv(summary.table(_accepted(st, p)), f"{_safe(p['name'])}.csv")


def _collect_pools(st, project: dict, accepted_rows: list[dict], sections_by_id: dict[str, dict]) -> list[dict]:
    """Собирает строки по мышечным пулам для всех принятых NeuN-срезов проекта."""
    out: list[dict] = []
    species = (project.get("species") or "").strip()
    for row in accepted_rows:
        s = sections_by_id.get(row["section"])
        if not s:
            continue
        run_dir = st.results.folder(row["job"])
        frozen = st.results.frozen(row["job"])
        base_id = frozen[0]["params"]["base"] if (frozen and frozen[0]["type"] == "section.borders") else row["job"]
        base_dir = st.results.folder(base_id)
        neurons_csv = run_dir / "neurons.csv" if (run_dir / "neurons.csv").is_file() else (base_dir / "neurons.csv")
        if not neurons_csv.is_file():
            continue
        res = _result(st, base_id)
        cands = list((res or {}).get("candidates") or [])
        if not cands:
            continue
        chosen = cands[0]
        if snap := row.get("source_snapshot"):
            overlay = st.sources.saved(snap)
            if overlay is None:
                continue  # не подменяем отсутствующий снимок заключения текущими источниками
        else:
            overlay = st.sources.on_map(base_dir, [chosen], species)
        geo_path = base_dir / "contours.geojson"
        turns = 0
        if geo_path.is_file():
            try:
                turns = int(json.loads(geo_path.read_text(encoding="utf-8")).get("quarter_turns") or 0)
            except (OSError, ValueError, TypeError):
                turns = 0
        tbl = pool_table(neurons_csv, overlay, chosen, turns=turns, width=int(s.get("width") or 0), height=int(s.get("height") or 0))
        for src in tbl.get("sources") or []:
            if motor := src.get("motor"):
                out.append({
                    "section_name": row["name"],
                    "level": row["level"],
                    "source_title": src["title"],
                    "muscle_title": "Мотонейронная зона (ChAT)",
                    "group_title": "Мотонейроны",
                    "chance": None,
                    "has_wide": False,
                    "core_left": motor["left"],
                    "core_right": motor["right"],
                    "core_total": motor["total"],
                    "wide_left": None,
                    "wide_right": None,
                    "wide_total": None,
                })
            for p_row in src.get("pools") or []:
                out.append({
                    "section_name": row["name"],
                    "level": row["level"],
                    "source_title": src["title"],
                    "muscle_title": p_row["title"],
                    "group_title": p_row["group_title"],
                    "chance": p_row.get("chance"),
                    "has_wide": bool(p_row.get("has_wide", True)),
                    "core_left": p_row["core_left"],
                    "core_right": p_row["core_right"],
                    "core_total": p_row["core_total"],
                    "wide_left": p_row["wide_left"],
                    "wide_right": p_row["wide_right"],
                    "wide_total": p_row["wide_total"],
                })
    return out


async def _report_bundle(request: Request, pid: str) -> dict:
    st = request.app.state
    p = st.projects.get(pid)
    all_sections = st.sections.by_project(pid)
    sections_by_id = {s["id"]: s for s in all_sections}
    section_names = {s["uid"]: s["name"] for s in all_sections}
    excluded: list[dict] = []
    accepted = await run_in_threadpool(_accepted, st, p, excluded)
    saved_series = st.projects.series(pid)
    series_rows: list[dict] = []
    dist_mm: dict[str, float] = {}
    if saved_series.get("order"):
        ser = await get_series(request, pid)
        series_rows = ser.get("rows") or []
        dist_mm = ser.get("distance_mm") or {}
    pools_rows = await run_in_threadpool(_collect_pools, st, p, accepted, sections_by_id)
    questions_doc = st.projects.questions(pid)
    return {
        "project": p,
        "accepted": accepted,
        "excluded": excluded,
        "total_sections": len(all_sections),
        "sections_by_id": sections_by_id,
        "section_names": section_names,
        "series_rows": series_rows,
        "distance_mm": dist_mm,
        "pools_rows": pools_rows,
        "questions_doc": questions_doc,
    }


@router.get("/projects/{pid}/summary.xlsx", dependencies=[Depends(observer)])
async def summary_xlsx(request: Request, pid: str):
    """Многолистовой отчёт проекта в формате Excel (.xlsx)."""
    ctx = await _report_bundle(request, pid)
    data = await run_in_threadpool(
        project_report.build_xlsx,
        ctx["project"],
        ctx["accepted"],
        series_rows=ctx["series_rows"],
        distance_mm=ctx["distance_mm"],
        pools_rows=ctx["pools_rows"],
        questions_doc=ctx["questions_doc"],
        section_names=ctx["section_names"],
        excluded=ctx["excluded"],
        version=__version__,
    )
    name = f"{_safe(ctx['project']['name'])}.xlsx"
    return Response(
        data,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(name)}"},
    )


@router.get("/projects/{pid}/summary.html", dependencies=[Depends(observer)])
async def summary_html(request: Request, pid: str, download: bool = False):
    """Автономный печатный HTML-отчёт проекта со встроенными векторными картами и графиками."""
    st = request.app.state
    ctx = await _report_bundle(request, pid)

    def make() -> str:
        thumbs = {
            r["section"]: project_report.section_thumbnail_svg(st.results.folder(r["job"]), r["level"])
            for r in ctx["accepted"]
        }
        return project_report.build_html(
            ctx["project"],
            ctx["accepted"],
            series_rows=ctx["series_rows"],
            distance_mm=ctx["distance_mm"],
            thumbnails=thumbs,
            pools_rows=ctx["pools_rows"],
            questions_doc=ctx["questions_doc"],
            section_names=ctx["section_names"],
            excluded=ctx["excluded"],
            total_sections=ctx["total_sections"],
            version=__version__,
        )

    html = await run_in_threadpool(make)
    headers = {"Content-Security-Policy": REPORT_CSP}
    if download:
        name = f"{_safe(ctx['project']['name'])}-report.html"
        headers["Content-Disposition"] = f"attachment; filename*=UTF-8''{quote(name)}"
    return Response(html, media_type="text/html; charset=utf-8", headers=headers)


@router.get("/projects/{pid}/figures.zip", dependencies=[Depends(observer)])
async def batch_figures(
    request: Request,
    pid: str,
    width_mm: float = Query(170, ge=30, le=400),
    lang: Literal["ru", "en"] = "ru",
    crop: Literal["gray", "cord"] = "gray",
    photo: bool = True,
    fill: bool = True,
    names: bool = True,
    cells: bool = True,
    legend: bool = True,
    scale: bool = True,
):
    """Пакетная выгрузка публикационных рисунков (SVG) для всех принятых срезов проекта в одном ZIP."""
    st = request.app.state
    p = st.projects.get(pid)
    accepted = await run_in_threadpool(_accepted, st, p)
    if not accepted:
        raise HTTPException(409, "в проекте нет принятых карт для выгрузки рисунков")
    sections_by_id = {s["id"]: s for s in st.sections.by_project(pid)}

    def pack() -> Path:
        folder = st.workspace / "state" / "uploads"
        folder.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=folder, suffix=".zip", delete=False) as tf:
            zip_path = Path(tf.name)
        manifest = {
            "project": p["name"],
            "animal": p.get("animal", ""),
            "version": __version__,
            "options": {
                "width_mm": width_mm, "lang": lang, "crop": crop,
                "photo": photo, "fill": fill, "names": names,
                "cells": cells, "legend": legend, "scale": scale,
            },
            "figures": [],
        }
        try:
            with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as z:
                used_files: set[str] = set()
                for idx, r in enumerate(accepted, start=1):
                    s = sections_by_id.get(r["section"])
                    if not s:
                        continue
                    run_dir = st.results.folder(r["job"])
                    res_path = run_dir / "result.json"
                    if not res_path.is_file():
                        continue
                    m = view.read(run_dir, res_path.stat().st_mtime, s["width"], s["height"])
                    img = turned(io.imread(st.workspace / s["image"]), m["quarter_turns"]) if photo else None
                    svg = figure.build(m, img, __version__, r["level"], width_mm, lang, crop, photo, fill, names, cells, legend, scale)
                    base_fn = f"{idx:02d}_{_safe(r['name'])}_{r['level']}"
                    fn = f"{base_fn}.svg"
                    n = 2
                    while fn.casefold() in used_files:
                        fn = f"{base_fn}_{n}.svg"
                        n += 1
                    used_files.add(fn.casefold())
                    z.writestr(fn, svg.encode("utf-8"))
                    del img, svg
                    manifest["figures"].append({
                        "file": fn,
                        "section": r["name"],
                        "level": r["level"],
                        "order": r.get("order"),
                        "job": r["job"],
                        "stain": r["stain"],
                    })
                z.writestr("manifest.json", json.dumps(manifest, ensure_ascii=False, indent=2).encode("utf-8"))
                readme = (
                    f"SpinalAtlas {__version__} — рисунки проекта «{p['name']}»\n"
                    f"Принятых срезов: {len(manifest['figures'])}\n"
                    f"Ширина: {width_mm:g} мм, язык: {lang}, кадрирование: {crop}\n"
                    f"Источник атласа: {figure.DEFAULT_ATLAS}\n"
                )
                z.writestr("README.txt", readme.encode("utf-8"))
            return zip_path
        except BaseException:
            zip_path.unlink(missing_ok=True)
            raise

    zpath = await run_in_threadpool(pack)
    out_name = f"{_safe(p['name'])}-figures.zip"
    return FileResponse(
        zpath,
        media_type="application/zip",
        filename=out_name,
        background=BackgroundTask(zpath.unlink, missing_ok=True),
    )


_WIN_RESERVED = {"CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(1, 10)), *(f"LPT{i}" for i in range(1, 10))}


def _safe(name: str) -> str:
    clean = re.sub(r'[\\/:*?"<>|\x00-\x1f]+', "_", name).strip(" .")[:80].strip(" .") or "проект"
    return f"_{clean}" if clean.upper() in _WIN_RESERVED else clean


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
