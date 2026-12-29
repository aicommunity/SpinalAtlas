"""Карта результата для экрана: области, контуры и нейроны в пикселях повёрнутого снимка."""
from __future__ import annotations

import csv
import json
from functools import lru_cache
from pathlib import Path

import cv2
import numpy as np
import shapely
from shapely.geometry import shape

from ..core import map_quality, report
from ..core.regions import A1, ORDER

SCREEN = 1  # знаков после запятой в координатах: точнее экран всё равно не покажет


def _rings(g: dict) -> list:
    polygons = [g["coordinates"]] if g["type"] == "Polygon" else g["coordinates"] if g["type"] == "MultiPolygon" else []
    return [np.round(np.asarray(r, float)[:, :2], SCREEN).tolist() for p in polygons for r in p]


def _label(g: dict) -> list[float]:
    """Место подписи: внутри самой области, а не в ядре, которое она окружает."""
    p = max(getattr(q := shape(g), "geoms", [q]), key=lambda t: t.area)
    c = shapely.maximum_inscribed_circle(p).coords[0] if p.geom_type == "Polygon" and p.is_valid else p.representative_point().coords[0]
    return [round(v, SCREEN) for v in c]


def _neurons(p: Path, turns: int, width: int, height: int) -> list[dict]:
    if not p.is_file():
        return []
    out = []
    with open(p, encoding="utf-8-sig", newline="") as f:
        for r in csv.DictReader(f):
            x, y, w, h = float(r["x_px"]), float(r["y_px"]), width, height
            for _ in range(turns):
                x, y, w, h = y, w - 1 - x, h, w
            out.append({"id": int(r["id"]), "at": [round(x, 1), round(y, 1)], "region": r["region"], "weight": float(r["weight"]), "other": r["alternative"],
                        "other_weight": float(r["alternative_weight"] or 0), "sure": r["sure"] == "1", "source": r["source"], "area_px": r["area_px"] or None})
    return out


@lru_cache(16)
def read(run: Path, stamp: float, width: int, height: int) -> dict:
    """width, height — размер снимка до поворота."""
    res = json.loads((run / "result.json").read_text(encoding="utf-8"))
    geo = json.loads((run / "contours.geojson").read_text(encoding="utf-8"))
    turns = geo.get("quarter_turns", 0)
    out = {"quarter_turns": turns, "width": height if turns % 2 else width, "height": width if turns % 2 else height, "gray": [], "cord": [], "canal": None, "origin": {}, "regions": {}, "hand": []}
    for f in geo["features"]:
        p, g = f["properties"], f["geometry"]
        if p["name"] in ("gray_matter", "cord", "canal") and "candidate" not in p:
            k = {"gray_matter": "gray"}.get(p["name"], p["name"])
            out["origin"][k] = p.get("origin")
            out[k] = g["coordinates"] if g["type"] == "Point" else _rings(g)
        elif p["name"] == "border" and p["origin"] == "manual":
            out["hand"].append(np.round(np.asarray(g["coordinates"], float), SCREEN).tolist())
        elif "candidate" in p:
            out["regions"].setdefault(p["candidate"], []).append({"name": p["name"], "side": p["side"], "origin": p.get("origin", "atlas"), "rings": _rings(g), "at": _label(g)})
    L, weights = res["level"], res.get("weights") or res["candidates"]
    out["candidates"] = [{"id": i, "title": report.pos_name(i), "probability": L["positions"][i], "weight": weights[i]} for i in res["candidates"]]
    out["level"] = {k: L.get(k) for k in ("best_segment", "mass_within_1", "refused", "limit", "unlimited", "age", "zone")}
    if "research" in L:
        out["level"]["research"] = L["research"]
    out["level"]["top"] = sorted(L["segments"].items(), key=lambda t: -t[1])[:6]
    out["table"] = [{**r, "name": r.get("name") or r.get("region"), "area": r.get("area", r.get("area_share"))} for r in res["regions"]]
    out |= {k: res.get(k) for k in ("reason", "assigned", "unassigned", "outside", "measurement_position", "unassigned_area_share", "sure_share", "gray_mm2", "um_per_px", "position", "turn_hint", "manual", "neurons", "inside", "auto_contour_dice", "fraction", "doubts", "atlas")}
    out["count"] = out.pop("neurons")
    if "map_issue" in res:
        out["map_issue"] = res["map_issue"]
    if not L["refused"] and (warning := map_quality.saved_reason(res, run / "contours.geojson")):
        out["doubts"] = [*(out["doubts"] or []), f"Только для истории. {warning}"]
    out["neurons"] = _neurons(run / "neurons.csv", turns, width, height)
    out["names"] = [{"name": n, "color": report.COLORS.get(n, "#888888"), "title": report.FULL.get(n, ""), "group": A1.get(n, "")} for n in ORDER]
    out["doubt"] = (run / "agreement.tif").is_file()
    return out


@lru_cache(16)
def doubt(run: Path, stamp: float, limit: float) -> bytes:
    """Прозрачный слой со штриховкой там, где варианты уровня расходятся."""
    agree = cv2.imdecode(np.fromfile(run / "agreement.tif", np.uint8), cv2.IMREAD_GRAYSCALE)
    labels = cv2.imdecode(np.fromfile(run / "labels.tif", np.uint8), cv2.IMREAD_GRAYSCALE)
    gray = cv2.imdecode(np.fromfile(run / "mask_gray_matter.tif", np.uint8), cv2.IMREAD_GRAYSCALE)
    inside = cv2.resize(gray, agree.shape[::-1], interpolation=cv2.INTER_NEAREST) > 0
    weak = ((agree < limit * 255) | (labels == 0)) & inside
    y, x = np.indices(weak.shape)
    out = np.zeros((*weak.shape, 4), np.uint8)
    out[weak] = (60, 60, 60, 90)
    out[weak & ((x + y) % 9 < 3)] = (30, 30, 30, 220)
    return cv2.imencode(".png", out)[1].tobytes()
