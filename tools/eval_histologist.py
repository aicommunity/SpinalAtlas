"""Приёмка и сравнительная оценка разметки гистолога: сравнение 0.0.2 (v1/v3) и 0.0.3 (v2/v4).

Использование:
  python tools/eval_histologist.py <папка_или_архив_разметки> [--out report.md] [--json metrics.json]
  python tools/eval_histologist.py --synthetic [--out report.md]

Формат manifest.json в пакете гистолога:
  {
    "items": [
      {
        "id": "slice-01",
        "image": "images/slice-01.png",
        "stain": "myelin",               # myelin | neun
        "um_per_px": 4.0,                # опционально
        "quarter_turns": 0,              # опционально
        "age_group": "adult",            # adult | young | ""
        "segment_gt": "T6",              # истинный сегмент C1..Co2
        "gray_gt": [[x, y], ...],        # опционально: ручной контур серого вещества (px)
        "cord_gt": [[x, y], ...],        # опционально: ручной контур всего среза (px)
        "regions_gt": "gt/slice-01.geojson"  # опционально: GeoJSON пластин A1–A3
      }
    ]
  }
"""
from __future__ import annotations

import argparse
import json
import sys
import tempfile
import zipfile
from pathlib import Path

import numpy as np
from shapely.geometry import Polygon, shape

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from spinalatlas.core import io, pipeline, regions, segments, synthetic  # noqa: E402
from spinalatlas.core.paths import init_workspace, use_workspace  # noqa: E402

SEG_IDX = {s: i for i, s in enumerate(segments.CAT)}
REG_OF = {s: (0 if s.startswith("C") and not s.startswith("Co") else 1 if s.startswith("T") else 2 if s.startswith("L") else 3 if s.startswith("S") else 4) for s in segments.CAT}


def _poly_dice(a: Polygon | None, b: Polygon | None) -> float | None:
    if a is None or b is None or a.is_empty or b.is_empty:
        return None
    a, b = a.buffer(0), b.buffer(0)
    denom = a.area + b.area
    return float(2.0 * a.intersection(b).area / denom) if denom > 0 else 0.0


def _load_geojson_polys(path: Path) -> dict[str, Polygon]:
    data = json.loads(path.read_text(encoding="utf-8"))
    by_name: dict[str, list[Polygon]] = {}
    for feat in data.get("features", []):
        props = feat.get("properties") or {}
        name = props.get("name")
        if not name:
            continue
        geom = shape(feat["geometry"]).buffer(0)
        by_name.setdefault(name, []).append(geom)
    from shapely.ops import unary_union
    return {k: unary_union(v).buffer(0) for k, v in by_name.items()}


def _region_dice(pred_geojson: Path, gt_polys: dict[str, Polygon], primary_pos: str | None = None) -> tuple[float | None, float | None]:
    """Средний Dice по крупным группам A1 и отдельным пластинам/ядрам A2–A3 для ведущей позиции карты."""
    if not pred_geojson.is_file() or not gt_polys:
        return None, None
    data = json.loads(pred_geojson.read_text(encoding="utf-8"))
    feats = [f for f in data.get("features", []) if (f.get("properties") or {}).get("origin") == "atlas"]
    if not feats:
        return None, None
    # Фильтруем к ведущей позиции (measurement_position или кандидат с наибольшим весом), не объединяя всех 3 кандидатов.
    if primary_pos is None:
        by_cand: dict[str, float] = {}
        for f in feats:
            props = f.get("properties") or {}
            cand = props.get("candidate")
            if isinstance(cand, str):
                by_cand[cand] = max(by_cand.get(cand, -1.0), float(props.get("weight") or 0.0))
        if by_cand:
            primary_pos = max(by_cand, key=by_cand.get)
    pred_a23: dict[str, list[Polygon]] = {}
    pred_a1: dict[str, list[Polygon]] = {}
    for feat in feats:
        props = feat.get("properties") or {}
        if primary_pos is not None and props.get("candidate") not in (None, primary_pos):
            continue
        name = props.get("name")
        if not name or name not in regions.A1:
            continue
        geom = shape(feat["geometry"]).buffer(0)
        pred_a23.setdefault(name, []).append(geom)
        pred_a1.setdefault(regions.A1[name], []).append(geom)
    if not pred_a23:
        return None, None
    from shapely.ops import unary_union
    gt_a1: dict[str, list[Polygon]] = {}
    for name, poly in gt_polys.items():
        if name in regions.A1:
            gt_a1.setdefault(regions.A1[name], []).append(poly)
    d23 = [_poly_dice(unary_union(pred_a23[k]), gt_polys[k]) for k in gt_polys if k in pred_a23]
    d1 = [_poly_dice(unary_union(pred_a1[k]), unary_union(gt_a1[k])) for k in gt_a1 if k in pred_a1]
    a23 = float(np.mean([v for v in d23 if v is not None])) if any(v is not None for v in d23) else None
    a1 = float(np.mean([v for v in d1 if v is not None])) if any(v is not None for v in d1) else None
    return a1, a23


def _eval_one(ws: Path, item: dict, base_dir: Path, *, map_version: int, research_version: int) -> dict:
    img_path = (base_dir / item["image"]).resolve()
    stain = item.get("stain", "myelin")
    out_dir = ws / "runs" / f"{item['id']}-mv{map_version}-rv{research_version}"
    cfg = {
        "id": item["id"],
        "image": str(img_path),
        "stain": stain,
        "um_per_px": item.get("um_per_px"),
        "quarter_turns": int(item.get("quarter_turns", 0)),
        "map_version": map_version,
        "research_version": research_version,
        "level": {"fraction_log_sd": 0.6, "min_mass": 0.5, "measure": "iou_stretch", "age": item.get("age_group", "adult")},
        "candidates": 3,
        "min_agreement": 0.7,
        "contour": "checked" if map_version >= 2 else "rules",
    }
    if stain == "neun":
        pts_file = item.get("points")
        if not pts_file:
            return {"id": item["id"], "error": "Для NeuN требуются точки нейронов"}
        cfg["points"] = str((base_dir / pts_file).resolve())
    with use_workspace(ws):
        try:
            run = pipeline.run_config(cfg, out_dir)
        except Exception as exc:
            return {"id": item["id"], "error": str(exc)}

    res = run["result"]
    lev = res.get("level") or {}
    r_note = lev.get("research") or {}
    gt_seg = item.get("segment_gt")
    pred_primary = None if lev.get("refused") else lev.get("best_segment")
    pred_research = r_note.get("segment") if isinstance(r_note, dict) else None
    pred_used = pred_research or pred_primary

    def _err(p: str | None) -> int | None:
        if p in SEG_IDX and gt_seg in SEG_IDX:
            return abs(SEG_IDX[p] - SEG_IDX[gt_seg])
        return None

    ci_hit = None
    iv = r_note.get("interval") if isinstance(r_note, dict) else None
    if isinstance(iv, list) and len(iv) == 2 and gt_seg in SEG_IDX and iv[0] in SEG_IDX and iv[1] in SEG_IDX:
        ci_hit = SEG_IDX[iv[0]] <= SEG_IDX[gt_seg] <= SEG_IDX[iv[1]]

    contour_dice = None
    if item.get("gray_gt") and (out_dir / "contours.geojson").is_file():
        gt_poly = Polygon(item["gray_gt"]).buffer(0)
        cg = json.loads((out_dir / "contours.geojson").read_text(encoding="utf-8"))
        gm_feats = [shape(f["geometry"]).buffer(0) for f in cg.get("features", []) if (f.get("properties") or {}).get("name") == "gray_matter"]
        if gm_feats:
            contour_dice = _poly_dice(gm_feats[0], gt_poly)

    a1_dice, a23_dice = None, None
    if item.get("regions_gt"):
        gt_regs = _load_geojson_polys((base_dir / item["regions_gt"]).resolve())
        cands = res.get("candidates")
        primary_pos = res.get("measurement_position") or (next(iter(cands)) if isinstance(cands, dict) and cands else None)
        a1_dice, a23_dice = _region_dice(out_dir / "contours.geojson", gt_regs, primary_pos=primary_pos)

    return {
        "id": item["id"],
        "stain": stain,
        "gt": gt_seg,
        "refused": bool(lev.get("refused")),
        "primary": pred_primary,
        "research": pred_research,
        "err_primary": _err(pred_primary),
        "err_research": _err(pred_research),
        "err_best": _err(pred_used),
        "region_primary_ok": (REG_OF[pred_primary] == REG_OF[gt_seg]) if (pred_primary in REG_OF and gt_seg in REG_OF) else None,
        "region_ok": (REG_OF[pred_used] == REG_OF[gt_seg]) if (pred_used in REG_OF and gt_seg in REG_OF) else None,
        "ci90_hit": ci_hit,
        "contour_dice": contour_dice,
        "a1_dice": a1_dice,
        "a23_dice": a23_dice,
    }


def _aggregate(rows: list[dict]) -> dict:
    ok = [r for r in rows if "error" not in r]
    errs = [r["err_best"] for r in ok if r["err_best"] is not None]
    errs_p = [r["err_primary"] for r in ok if r["err_primary"] is not None]
    errs_r = [r["err_research"] for r in ok if r["err_research"] is not None]
    regs = [r["region_ok"] for r in ok if r["region_ok"] is not None]
    regs_p = [r["region_primary_ok"] for r in ok if r["region_primary_ok"] is not None]
    cis = [r["ci90_hit"] for r in ok if r["ci90_hit"] is not None]
    cd = [r["contour_dice"] for r in ok if r["contour_dice"] is not None]
    a1 = [r["a1_dice"] for r in ok if r["a1_dice"] is not None]
    a23 = [r["a23_dice"] for r in ok if r["a23_dice"] is not None]
    return {
        "total": len(rows),
        "errors": len(rows) - len(ok),
        "refused": sum(r["refused"] for r in ok),
        "exact": round(float(np.mean([e == 0 for e in errs])), 4) if errs else None,
        "within_1": round(float(np.mean([e <= 1 for e in errs])), 4) if errs else None,
        "within_2": round(float(np.mean([e <= 2 for e in errs])), 4) if errs else None,
        "mae": round(float(np.mean(errs)), 3) if errs else None,
        "primary_within_1": round(float(np.mean([e <= 1 for e in errs_p])), 4) if errs_p else None,
        "primary_mae": round(float(np.mean(errs_p)), 3) if errs_p else None,
        "primary_region": round(float(np.mean(regs_p)), 4) if regs_p else None,
        "research_within_1": round(float(np.mean([e <= 1 for e in errs_r])), 4) if errs_r else None,
        "research_mae": round(float(np.mean(errs_r)), 3) if errs_r else None,
        "region": round(float(np.mean(regs)), 4) if regs else None,
        "ci90_coverage": round(float(np.mean(cis)), 4) if cis else None,
        "contour_dice": round(float(np.mean(cd)), 4) if cd else None,
        "a1_dice": round(float(np.mean(a1)), 4) if a1 else None,
        "a23_dice": round(float(np.mean(a23)), 4) if a23 else None,
    }


def _make_synthetic_package(root: Path) -> Path:
    """Создаёт самотестовый синтетический пакет для проверки пайплайна приёмки без закрытых данных."""
    (root / "images").mkdir(parents=True)
    (root / "gt").mkdir(parents=True)
    items = []
    positions = ["C6_M", "T4_R", "T10_R", "L4_M", "L6_M", "S1_M"]
    for idx, pos in enumerate(positions):
        img, truth = synthetic.section(pos, "myelin", seed=300 + idx, um_per_px=4.0, strength=0.035)
        rel_img = f"images/{pos}.png"
        io.imwrite(root / rel_img, img)
        rel_gt = f"gt/{pos}.geojson"
        (root / rel_gt).write_text(json.dumps(truth["regions"], ensure_ascii=False), encoding="utf-8")
        gm_ring = np.array(shape(truth["gray_matter"]).exterior.coords).tolist()
        items.append({
            "id": pos, "image": rel_img, "stain": "myelin", "um_per_px": 4.0,
            "age_group": "adult", "segment_gt": pos.split("_")[0], "gray_gt": gm_ring, "regions_gt": rel_gt,
        })
    (root / "manifest.json").write_text(json.dumps({"items": items}, ensure_ascii=False, indent=2), encoding="utf-8")
    return root


def _items_from_spinalatlas_archive(pkg_dir: Path, manifest: dict) -> list[dict]:
    """Извлекает эталонные срезы из обычного архива SpinalAtlas (контуры gray.json + ответы из questions.json или conclusion.json)."""
    expert_seg: dict[str, str] = {}
    expert_age: dict[str, str] = {}
    for p in manifest.get("projects") or []:
        qf = pkg_dir / p["path"] / "questions.json"
        if not qf.is_file():
            continue
        qdata = json.loads(qf.read_text(encoding="utf-8"))
        for entry in qdata.get("sections") or []:
            uid = entry.get("section_uid")
            if not uid:
                continue
            for q in entry.get("questions") or []:
                ans = (q.get("answer") or "").strip()
                if q.get("kind") == "segment" and ans in SEG_IDX:
                    expert_seg[uid] = ans
                elif q.get("kind") == "age" and ans in ("adult", "young"):
                    expert_age[uid] = ans

    job_age: dict[str, str] = {}
    for j in manifest.get("jobs") or []:
        if j.get("type") == "section.myelin" and j.get("section"):
            ag = (j.get("params") or {}).get("age_group")
            if ag in ("adult", "young"):
                job_age[j["section"]] = ag

    items = []
    for s in manifest.get("sections") or []:
        sp = pkg_dir / s["path"]
        sec_file = sp / "снимок" / "section.json"
        if not sec_file.is_file():
            continue
        sec = json.loads(sec_file.read_text(encoding="utf-8"))
        stain = sec.get("stain") or "myelin"
        if stain not in ("myelin", "neun"):
            continue
        img_rel = (sp / "снимок" / sec["file"]).relative_to(pkg_dir).as_posix()
        uid = s.get("uid") or sec.get("uid") or ""
        seg_gt = expert_seg.get(uid)
        conc_file = sp / "разметка" / "conclusion.json"
        if not seg_gt and conc_file.is_file():
            cand = (json.loads(conc_file.read_text(encoding="utf-8")).get("level") or "").strip()
            if cand in SEG_IDX:
                seg_gt = cand
        gray_gt = None
        gray_file = sp / "разметка" / "gray.json"
        if gray_file.is_file():
            gray_gt = json.loads(gray_file.read_text(encoding="utf-8")).get("xy")
        if not seg_gt and not gray_gt:
            continue
        items.append({
            "id": s["id"],
            "image": img_rel,
            "stain": stain,
            "um_per_px": sec.get("um_per_px"),
            "quarter_turns": int(sec.get("quarter_turns") or 0),
            "age_group": expert_age.get(uid) or job_age.get(s["id"]) or "",
            "segment_gt": seg_gt,
            "gray_gt": gray_gt,
        })
    return items


def evaluate_package(pkg_dir: Path) -> dict:
    manifest = json.loads((pkg_dir / "manifest.json").read_text(encoding="utf-8"))
    if manifest.get("format") == "spinalatlas-archive":
        items = _items_from_spinalatlas_archive(pkg_dir, manifest)
    else:
        items = manifest.get("items") or []
    with tempfile.TemporaryDirectory() as tmp:
        ws = init_workspace(Path(tmp) / "ws")
        rows_002 = [_eval_one(ws, it, pkg_dir, map_version=1, research_version=3) for it in items]
        rows_003 = [_eval_one(ws, it, pkg_dir, map_version=2, research_version=4) for it in items]
    return {
        "v002": {"summary": _aggregate(rows_002), "rows": rows_002},
        "v003": {"summary": _aggregate(rows_003), "rows": rows_003},
    }


def format_markdown(report: dict) -> str:
    s2, s3 = report["v002"]["summary"], report["v003"]["summary"]
    fmt = lambda v, pct=True: "—" if v is None else (f"{100 * v:.1f} %" if pct else f"{v:.3f}")
    lines = [
        "# Сравнительный отчёт приёмки разметки гистолога (0.0.2 vs 0.0.3)",
        "",
        "| Метрика | 0.0.2 (map v1 / res v3) | 0.0.3 (map v2 / res v4) |",
        "|---|---:|---:|",
        f"| Всего срезов / ошибок | {s2['total']} / {s2['errors']} | {s3['total']} / {s3['errors']} |",
        f"| Отказов основной карты | {s2['refused']} | {s3['refused']} |",
        f"| Точный сегмент | {fmt(s2['exact'])} | {fmt(s3['exact'])} |",
        f"| В пределах ±1 сегмента | {fmt(s2['within_1'])} | {fmt(s3['within_1'])} |",
        f"| В пределах ±2 сегментов | {fmt(s2['within_2'])} | {fmt(s3['within_2'])} |",
        f"| MAE (сегментов, итог) | {fmt(s2['mae'], False)} | {fmt(s3['mae'], False)} |",
        f"| Основная карта ±1 / MAE | {fmt(s2['primary_within_1'])} / {fmt(s2['primary_mae'], False)} | {fmt(s3['primary_within_1'])} / {fmt(s3['primary_mae'], False)} |",
        f"| Доп. оценка (v3 / v4) ±1 / MAE | {fmt(s2['research_within_1'])} / {fmt(s2['research_mae'], False)} | {fmt(s3['research_within_1'])} / {fmt(s3['research_mae'], False)} |",
        f"| Точность отдела (C/T/L/S/Co) | {fmt(s2['region'])} | {fmt(s3['region'])} |",
        f"| Покрытие 90 % интервала | {fmt(s2['ci90_coverage'])} | {fmt(s3['ci90_coverage'])} |",
        f"| Контур серого вещества (Dice) | {fmt(s2['contour_dice'])} | {fmt(s3['contour_dice'])} |",
        f"| Крупные области A1 (Dice) | {fmt(s2['a1_dice'])} | {fmt(s3['a1_dice'])} |",
        f"| Пластины и ядра A2–A3 (Dice) | {fmt(s2['a23_dice'])} | {fmt(s3['a23_dice'])} |",
        "",
        "## По срезам",
        "",
        "| Срез | Истина | 0.0.2 (основн./доп.) | 0.0.3 (основн./доп.) | Контур Dice | A1 Dice (0.0.2 → 0.0.3) |",
        "|---|---|---|---|---:|---:|",
    ]
    for r2, r3 in zip(report["v002"]["rows"], report["v003"]["rows"]):
        if "error" in r2 or "error" in r3:
            lines.append(f"| {r2['id']} | {r2.get('gt', '—')} | err: {r2.get('error', 'ok')} | err: {r3.get('error', 'ok')} | — | — |")
            continue
        c2 = f"{r2['primary'] or 'отказ'} / {r2['research'] or '—'}"
        c3 = f"{r3['primary'] or 'отказ'} / {r3['research'] or '—'}"
        lines.append(f"| {r3['id']} | {r3['gt'] or '—'} | {c2} | {c3} | {fmt(r3['contour_dice'])} | {fmt(r2['a1_dice'])} → {fmt(r3['a1_dice'])} |")
    return "\n".join(lines) + "\n"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("package", nargs="?", type=Path, help="Папка или ZIP с manifest.json")
    parser.add_argument("--synthetic", action="store_true", help="Самотест на 6 синтетических срезах C/T/L/S")
    parser.add_argument("--out", type=Path, help="Путь для сохранения Markdown-отчёта")
    parser.add_argument("--json", type=Path, dest="json_out", help="Путь для сохранения JSON-метрик")
    args = parser.parse_args()

    if not args.synthetic and not args.package:
        parser.error("Укажите путь к пакету разметки или флаг --synthetic")

    with tempfile.TemporaryDirectory() as tmp:
        if args.synthetic:
            pkg = _make_synthetic_package(Path(tmp) / "syn")
        elif args.package.suffix.lower() == ".zip":
            pkg = Path(tmp) / "pkg"
            with zipfile.ZipFile(args.package) as zf:
                zf.extractall(pkg)
        else:
            pkg = args.package
        rep = evaluate_package(pkg)

    md = format_markdown(rep)
    if args.out:
        args.out.write_text(md, encoding="utf-8")
    if args.json_out:
        args.json_out.write_text(json.dumps(rep, ensure_ascii=False, indent=2), encoding="utf-8")
    print(md)


if __name__ == "__main__":
    main()
