"""Проверки качества: какие есть, что им нужно и какой результат считается хорошим.

Пределы записаны в настройке проверки (раздел expected) до запуска и под результат не подгоняются.
"""
from __future__ import annotations

import csv
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

import cv2
import numpy as np

from . import assign, atlas, evalneu, evalreg, harnie, io, level, lyakhov2025, neurons, regions, segment
from .paths import config_path


def table(rows: list[tuple], head: tuple) -> str:
    w = [max(len(str(r[i])) for r in [head, *rows]) for i in range(len(head))]

    def line(r):
        return "  ".join(str(v).ljust(n) for v, n in zip(r, w))
    return "\n".join([line(head), "  ".join("-" * n for n in w), *map(line, rows)])


def stage0(cfg: dict, run) -> dict:
    """Опорные числа лаборатории: срез section и две панорамы одного среза panoramas."""
    at = atlas.load()
    ref = {k: level.from_atlas(v) for k, v in at.items() if "cord" in v}
    ids = list(ref)
    out = {"atlas_positions": len(at), "atlas_with_cord": len(ref),
           "c3_fraction_min": min(ref[i]["fraction"] for i in ids if i.startswith("C3_")),
           "c3_fraction_max": max(ref[i]["fraction"] for i in ids if i.startswith("C3_"))}

    img = io.imread(cfg["section"])
    s = segment.myelin(img)
    out["section_canal"] = s["canal"]
    out["section_fraction"] = float(s["gm"].sum() / s["cord"].sum())
    sides = [level.from_masks(s["gm"], s["cord"], s["canal"], k) for k in ("left", "right")]
    for m in ("iou_cord", "iou_shape", "hu"):
        d = level.distance(sides, list(ref.values()), m)
        order = d.argsort(1)
        c3 = [ids.index(i) for i in ids if i.startswith("C3_")]
        out[f"section_{m}_c3_to_best"] = [round(float(v), 2) for v in d[:, c3].min(1) / d.min(1)]
        out[f"section_{m}_top6"] = [" ".join(ids[j] for j in o[:6]) for o in order]
        out[f"section_{m}_best_c3_rank"] = min(1 + int(np.where(o == ids.index(c))[0][0]) for o in order for c in ids if c.startswith("C3_"))
        out |= {f"atlas_{m}_{k}": v for k, v in level.self_check(ref, m).items()}
    view = cv2.resize(img, s["gm"].shape[::-1], interpolation=cv2.INTER_AREA)
    for mask, color in ((s["cord"], (0, 0, 255)), (s["gm"], (0, 200, 0))):
        cs, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)
        cv2.drawContours(view, cs, -1, color, 2)
    if s["canal"]:
        cv2.drawMarker(view, tuple(int(round(v)) for v in s["canal"]), (255, 0, 0), cv2.MARKER_CROSS, 25, 2)
    io.imwrite(run / "section_contours.png", view)

    a, b = (neurons.shrink(io.imread(p), 0.25) for p in cfg["panoramas"])
    r = neurons.register(a, b)
    out |= {f"panoramas_{k}": r[k] for k in ("matches", "inliers", "scale", "rotation_deg")}
    va, vb = neurons.valid_area(a), neurons.valid_area(b)
    va2b = cv2.warpAffine(va.astype(np.uint8), r["matrix"], vb.shape[::-1], flags=cv2.INTER_NEAREST) > 0
    vb2a = cv2.warpAffine(vb.astype(np.uint8), cv2.invertAffineTransform(r["matrix"]), va.shape[::-1], flags=cv2.INTER_NEAREST) > 0
    for t in (20, 30, 40):
        out[f"panoramas_count_t{t}"] = [neurons.count_dark(a, va, t), neurons.count_dark(b, vb, t)]
        out[f"panoramas_count_common_t{t}"] = [neurons.count_dark(a, va & vb2a, t), neurons.count_dark(b, vb & va2b, t)]
    return out


def _overlay(run) -> None:
    """Контуры поверх исходных схем, все позиции на одном листе."""
    at, tiles = atlas.load(), []
    for p in atlas.plates():
        r = at[p.id]
        img = cv2.cvtColor(p.image, cv2.COLOR_GRAY2BGR)
        for name, color in (("cord", (0, 0, 255)), ("gray_matter", (0, 160, 0))):
            xy = np.array(r[name].exterior.coords) / r["mm_per_px"]
            cv2.polylines(img, [np.round(np.c_[r["mid_px"] - xy[:, 0], r["zero_px"] - xy[:, 1]]).astype(np.int32)], True, color, 3)
        cv2.drawMarker(img, (r["mid_px"], round(r["zero_px"])), (255, 0, 0), cv2.MARKER_CROSS, 40, 4)
        t = cv2.resize(img[atlas.Y0:atlas.Y1, atlas.X0:atlas.X1], None, fx=0.34, fy=0.34, interpolation=cv2.INTER_AREA)
        cv2.putText(t, p.id, (4, 18), 0, 0.55, (0, 0, 0), 2)
        tiles.append(t)
    io.imwrite(run / "overlay.png", np.vstack([np.hstack(tiles[i:i + 12]) for i in range(0, len(tiles), 12)]))


def atlas_areas(cfg: dict, run) -> dict:
    """Площади оцифрованных контуров против S, напечатанных на схемах (среднее ± SD по 5 срезам)."""
    at = atlas.load()
    _overlay(run)
    rows, bad = [], []
    with open(io.resolve(cfg["printed"]), encoding="utf-8-sig", newline="") as f:
        for p in csv.DictReader(f):
            r = at[p["id"]]
            for name, got, want, sd in (
                    ("gray", r["gray_mm2"], float(p["gray"]), float(p["gray_sd"])),
                    ("white", (r["cord_mm2"] or 0) - r["gray_mm2"], float(p["white"]), float(p["white_sd"]))):
                rel = got / want - 1
                ok = abs(rel) <= cfg["tolerance"] or abs(got - want) <= sd
                rows.append({"id": p["id"], "area": name, "got": round(got, 3), "printed": want, "sd": sd, "rel": round(rel, 4), "ok": ok})
                if not ok:
                    bad.append((p["id"], name, f"{got:.2f}", f"{want:.2f} ± {sd:.2f}", f"{100 * rel:+.1f} %"))
    with open(run / "areas.csv", "w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, list(rows[0]))
        w.writeheader()
        w.writerows(rows)
    if bad:
        (run / "outside.txt").write_text(table(bad, ("позиция", "вещество", "получено", "напечатано", "отличие")), encoding="utf-8")
    out = {"checked": len(rows), "ok": sum(r["ok"] for r in rows)}
    by = {(r["id"], r["area"]): r for r in rows}
    frac = [np.diff([by[i, "gray"][k] / (by[i, "gray"][k] + by[i, "white"][k]) for k in ("printed", "got")])[0] for i in at]
    out |= {"fraction_median_diff": float(np.median(frac)), "fraction_median_abs_diff": float(np.median(np.abs(frac)))}
    for n in ("gray", "white"):
        e = np.array([r["rel"] for r in rows if r["area"] == n])
        out |= {f"{n}_median_rel": float(np.median(e)), f"{n}_median_abs_rel": float(np.median(np.abs(e))), f"{n}_ok": int(sum(r["ok"] for r in rows if r["area"] == n))}
    return out


@dataclass(frozen=True)
class Check:
    title: str
    about: str
    run: Callable[[dict, Path], dict]
    needs: str = ""  # чего нет в пакете; пусто — работает сразу после установки


CHECKS = {
    "atlas": Check("Площади атласа", "Площади оцифрованных контуров против напечатанных в атласе", atlas_areas),
    "register": Check("Совмещение", "Известные деформации и перенос пластин между соседними позициями", evalreg.evaluate),
    "assign": Check("Нейроны по пластинам", "Пластина нейрона на панелях NeuN атласа при переносе с соседней позиции", assign.evaluate),
    "stage0": Check("Опорные числа", "Уровень среза лаборатории и повторяемость двух панорам", stage0, "снимки лаборатории"),
    "lyakhov2025": Check("Опыт 2025 года", "Сегменты L1–L7 атласа Рекседа узнаются по атласу 2022 года", lyakhov2025.evaluate, "PDF статьи"),
    "harnie": Check("Уровень на другой кошке", "Сечения независимой 3D-модели C3–S2", harnie.evaluate, "модель Harnie 2026, 2,3 ГБ"),
    "neurons": Check("Простые детекторы", "HSV и классический детектор на размеченных фрагментах", evalneu.evaluate, "снимки лаборатории и разметка"),
    "nets": Check("Нейросети", "Cellpose и StarDist на размеченных фрагментах", evalneu.evaluate_nets, "маски сетей и разметка"),
    "combined": Check("Объединённый детектор", "Cellpose, дополненный StarDist", evalneu.evaluate_combined, "маски сетей и разметка"),
}


EDITABLE = ("register", "assign")


def _config(name: str) -> str:
    return name if CHECKS[name].needs else f"pkg:configs/{name}.yaml"


def available(name: str) -> bool:
    return config_path(_config(name)).is_file()


def judge(cfg: dict, metrics: dict) -> list[dict]:
    """Показатели с пределами. ok: True, False или None, если предел не задан."""
    rows = []
    for k, v in metrics.items():
        exp = (cfg.get("expected") or {}).get(k)
        rows.append({"name": k, "value": v, "low": exp[0] if exp else None, "high": exp[1] if exp else None,
                     "ok": bool(exp[0] <= v <= exp[1]) if exp else None})
    return rows


def run_check(name: str, out: Path | None = None, cfg: dict | None = None, *, edited_atlas: bool = False) -> dict:
    """Эталонные проверки всегда используют настройки из пакета. Для оценки правок нужен отдельный запуск."""
    if edited_atlas and name not in EDITABLE:
        raise ValueError("правки областей применимы только к проверкам register и assign")
    cfg = cfg if cfg is not None else io.load_config(_config(name))
    out = io.new_run(f"{name}-edited" if edited_atlas else name, cfg) if out is None else io.stamp(out, cfg)
    source = {}
    if CHECKS[name].needs:  # дополнительные исследования используют свои настройки и рабочее пространство
        metrics = CHECKS[name].run(cfg, out)
    else:
        edits = regions.current_edits() if edited_atlas else {}
        source["atlas_source"] = "edited" if edited_atlas else "builtin"
        if edited_atlas:
            snapshot = out / "atlas_edits.json"
            io.write_json(snapshot, edits)
            source["atlas_edits_sha256"] = io.sha256(snapshot.resolve())
        with regions.use_snapshot(edits):
            metrics = CHECKS[name].run(cfg, out)
    io.write_json(out / "metrics.json", metrics)
    rows = judge(cfg, metrics)
    summary = {"check": name, "title": CHECKS[name].title, "rows": rows, "failed": sum(r["ok"] is False for r in rows), "limits": sum(r["ok"] is not None for r in rows), **source}
    io.write_json(out / "check.json", summary)
    return {**summary, "out": str(out)}


def text(summary: dict) -> str:
    rows = [(r["name"], f"{r['value']:.4g}" if isinstance(r["value"], float) else r["value"],
             "" if r["ok"] is None else f"{'да' if r['ok'] else 'НЕТ'} [{r['low']}; {r['high']}]") for r in summary["rows"]]
    source = f"Атлас с правками, SHA-256 {summary['atlas_edits_sha256']}\n" if "atlas_edits_sha256" in summary else ""
    return source + table(rows, ("показатель", "значение", "в ожидаемых пределах")) + f"\n\nрезультаты: {summary['out']}\nвне пределов: {summary['failed']}"
