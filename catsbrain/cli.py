"""Команды: catsbrain manifest | atlas | edit <позиция> | run <config> | eval <проверка>."""
from __future__ import annotations

import argparse
import csv
import sys

import cv2
import numpy as np

from . import assign, atlas, evalneu, evalreg, harnie, io, level, lyakhov2025, neurons, segment


def _table(rows: list[tuple], head: tuple) -> str:
    w = [max(len(str(r[i])) for r in [head, *rows]) for i in range(len(head))]
    line = lambda r: "  ".join(str(v).ljust(n) for v, n in zip(r, w))
    return "\n".join([line(head), "  ".join("-" * n for n in w), *map(line, rows)])


def cmd_manifest(_):
    rows = io.build_manifest("configs/manifest.yaml", "data/manifest.csv")
    print(f"data/manifest.csv: {len(rows)} записей")


def cmd_atlas(_):
    idx = atlas.build("data/atlas2022", "atlas")
    print(f"позиций: {len(idx)}")
    for r in idx:
        if r["flags"]:
            print(" ", r["id"], ", ".join(r["flags"]))
    from . import lamina
    for pid, problems in lamina.rebuild().items():
        print("  области", pid + ":", "; ".join(problems) or "проблем нет")


def eval_stage0(cfg: dict, run) -> dict:
    """Повторяет числа, на которых основан план."""
    at = atlas.load("atlas")
    ref = {k: level.from_atlas(v) for k, v in at.items() if "cord" in v}
    ids = list(ref)
    out = {"atlas_positions": len(at), "atlas_with_cord": len(ref),
           "c3_fraction_min": min(ref[i]["fraction"] for i in ids if i.startswith("C3_")),
           "c3_fraction_max": max(ref[i]["fraction"] for i in ids if i.startswith("C3_"))}

    img = io.imread(cfg["labmyelin"])
    s = segment.myelin(img)
    out["labmyelin_canal"] = s["canal"]
    out["labmyelin_fraction"] = float(s["gm"].sum() / s["cord"].sum())
    sides = [level.from_masks(s["gm"], s["cord"], s["canal"], k) for k in ("left", "right")]
    for m in ("iou_cord", "iou_shape", "hu"):
        d = level.distance(sides, list(ref.values()), m)
        order = d.argsort(1)
        c3 = [ids.index(i) for i in ids if i.startswith("C3_")]
        out[f"labmyelin_{m}_c3_to_best"] = [round(float(v), 2) for v in d[:, c3].min(1) / d.min(1)]
        out[f"labmyelin_{m}_top6"] = [" ".join(ids[j] for j in o[:6]) for o in order]
        out[f"labmyelin_{m}_best_c3_rank"] = min(1 + int(np.where(o == ids.index(c))[0][0]) for o in order for c in ids if c.startswith("C3_"))
        out |= {f"atlas_{m}_{k}": v for k, v in level.self_check(ref, m).items()}
    view = cv2.resize(img, s["gm"].shape[::-1], interpolation=cv2.INTER_AREA)
    for mask, color in ((s["cord"], (0, 0, 255)), (s["gm"], (0, 200, 0))):
        cs, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)
        cv2.drawContours(view, cs, -1, color, 2)
    if s["canal"]:
        cv2.drawMarker(view, tuple(int(round(v)) for v in s["canal"]), (255, 0, 0), cv2.MARKER_CROSS, 25, 2)
    io.imwrite(run / "labmyelin_contours.png", view)

    a, b = (neurons.shrink(io.imread(p), 0.25) for p in cfg["labneun"])
    r = neurons.register(a, b)
    out |= {f"labneun_{k}": r[k] for k in ("matches", "inliers", "scale", "rotation_deg")}
    va, vb = neurons.valid_area(a), neurons.valid_area(b)
    va2b = cv2.warpAffine(va.astype(np.uint8), r["matrix"], vb.shape[::-1], flags=cv2.INTER_NEAREST) > 0
    vb2a = cv2.warpAffine(vb.astype(np.uint8), cv2.invertAffineTransform(r["matrix"]), va.shape[::-1], flags=cv2.INTER_NEAREST) > 0
    for t in (20, 30, 40):
        out[f"labneun_count_t{t}"] = [neurons.count_dark(a, va, t), neurons.count_dark(b, vb, t)]
        out[f"labneun_count_common_t{t}"] = [neurons.count_dark(a, va & vb2a, t), neurons.count_dark(b, vb & va2b, t)]
    return out


def _overlay(run) -> None:
    """Контуры поверх исходных схем, все позиции на одном листе."""
    at, tiles = atlas.load("atlas"), []
    for p in atlas.plates("data/atlas2022"):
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


def eval_atlas(cfg: dict, run) -> dict:
    """Площади оцифрованных контуров против S, напечатанных на схемах (среднее ± SD по 5 срезам)."""
    at = atlas.load("atlas")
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
        print(_table(bad, ("позиция", "вещество", "получено", "напечатано", "отличие")))
    out = {"checked": len(rows), "ok": sum(r["ok"] for r in rows)}
    by = {(r["id"], r["area"]): r for r in rows}
    frac = [np.diff([by[i, "gray"][k] / (by[i, "gray"][k] + by[i, "white"][k]) for k in ("printed", "got")])[0] for i in at]
    out |= {"fraction_median_diff": float(np.median(frac)), "fraction_median_abs_diff": float(np.median(np.abs(frac)))}
    for n in ("gray", "white"):
        e = np.array([r["rel"] for r in rows if r["area"] == n])
        out |= {f"{n}_median_rel": float(np.median(e)), f"{n}_median_abs_rel": float(np.median(np.abs(e))), f"{n}_ok": int(sum(r["ok"] for r in rows if r["area"] == n))}
    return out


EVALS = {"stage0": eval_stage0, "atlas": eval_atlas, "lyakhov2025": lyakhov2025.evaluate, "register": evalreg.evaluate, "harnie": harnie.evaluate, "neurons": evalneu.evaluate, "nets": evalneu.evaluate_nets, "combined": evalneu.evaluate_combined, "assign": assign.evaluate}


def cmd_eval(args) -> int:
    cfg = io.load_yaml(f"configs/{args.name}.yaml")
    run = io.new_run(args.name, cfg)
    out = EVALS[args.name](cfg, run)
    io.write_json(run / "metrics.json", out)
    failed = 0
    rows = []
    for k, v in out.items():
        exp = cfg.get("expected", {}).get(k)
        mark = ""
        if exp is not None:
            ok = exp[0] <= v <= exp[1]
            failed += not ok
            mark = f"{'да' if ok else 'НЕТ'} [{exp[0]}; {exp[1]}]"
        rows.append((k, f"{v:.4g}" if isinstance(v, float) else v, mark))
    print(_table(rows, ("показатель", "значение", "в ожидаемых пределах")))
    print(f"\nрезультаты: {run}\nвне пределов: {failed}")
    return int(failed > 0)


def cmd_edit(args):
    from . import edit
    edit.open_window(args.position)


def cmd_points(args):
    from . import points
    points.open_window(args.tile)


def cmd_run(args):
    from . import pipeline
    pipeline.run(args.config)


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(prog="catsbrain")
    sub = ap.add_subparsers(required=True)
    sub.add_parser("manifest", help="пересобрать опись данных").set_defaults(f=cmd_manifest)
    sub.add_parser("atlas", help="извлечь контуры A0 из PDF атласа").set_defaults(f=cmd_atlas)
    d = sub.add_parser("edit", help="обвести пластины позиции атласа в napari, например L4_M")
    d.add_argument("position")
    d.set_defaults(f=cmd_edit)
    n = sub.add_parser("points", help="проверить разметку нейронов фрагмента, например D1")
    n.add_argument("tile")
    n.set_defaults(f=cmd_points)
    c = sub.add_parser("run", help="обработать срез и построить отчёт, например configs/labmyelin.yaml")
    c.add_argument("config")
    c.set_defaults(f=cmd_run)
    e = sub.add_parser("eval", help="запустить проверку")
    e.add_argument("name", choices=list(EVALS))
    e.set_defaults(f=cmd_eval)
    a = ap.parse_args()
    sys.exit(a.f(a))
