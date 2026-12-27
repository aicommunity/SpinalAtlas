"""Итоги проекта и сравнение животных. Берутся только результаты, которые человек принял."""
from __future__ import annotations

import csv
import io as stdio

from .regions import A1, ORDER
from .segments import SEGMENTS

METRICS = {"density": "плотность нейронов, на мм²", "neurons": "нейронов на срезе", "area_mm2": "площадь, мм²", "share": "доля серого вещества"}
TRACE = ("project_uid", "section_uid", "image_sha256", "atlas_sha256", "source_snapshot", "conclusion_revision", "age_source", "age_group", "section_unassigned_area_share")
COLUMNS = ("project", "animal", "animal_group", "section", "order", "level", "stain", "region", "region_group", "neurons", "area_mm2", "density_per_mm2", "area_share", "borders_by_human", "job", "build",
           "measurement_position", "density_status", "sure", "section_assigned", "section_unassigned", "section_outside", *TRACE)


def regions(result: dict) -> list[dict]:
    """Области одного результата в общем виде: у миелина и NeuN поля называются по-разному."""
    out = []
    for r in result["regions"]:
        name = r.get("name") or r.get("region")
        if name in ORDER:
            out.append({"region": name, "group": A1.get(name, ""), "neurons": r.get("neurons"), "area_mm2": r.get("area_mm2"), "share": r.get("area", r.get("area_share")),
                        "density": r.get("density_per_mm2"), "manual": bool(r.get("manual")), "sure": r.get("sure"),
                        "measurement_position": result.get("measurement_position"), "density_status": result.get("density_status")})
    return out


def table(rows: list[dict]) -> str:
    """Длинная таблица «срез × область»: по строке на каждую область каждого среза."""
    f = stdio.StringIO()
    w = csv.DictWriter(f, COLUMNS, lineterminator="\n")
    w.writeheader()
    blank = lambda v: "" if v is None else round(v, 6) if isinstance(v, float) else v
    for s in rows:
        for r in s["regions"]:
            w.writerow({"project": s["project"], "animal": s["animal"], "animal_group": s["animal_group"], "section": s["name"], "order": blank(s["order"]), "level": s["level"], "stain": s["stain"], "region": r["region"],
                        "region_group": r["group"], "neurons": blank(r["neurons"]), "area_mm2": blank(r["area_mm2"]), "density_per_mm2": blank(r["density"]), "area_share": blank(r["share"]),
                        "borders_by_human": int(r["manual"]), "job": s["job"], "build": s["build"], "measurement_position": r.get("measurement_position"),
                        "density_status": r.get("density_status"), "sure": blank(r.get("sure")), "section_assigned": s.get("assigned"),
                        "section_unassigned": s.get("unassigned"), "section_outside": s.get("outside"), **{k: blank(s.get(k)) for k in TRACE}})
    return "\ufeff" + f.getvalue()  # с меткой кодировки Excel открывает кириллицу сразу


def animal(sections: list[dict], metric: str, first: str | None = None, last: str | None = None, grouped: bool = False, order: list[str] = SEGMENTS) -> dict[str, dict]:
    """Одно число на область для одного животного.

    Плотность — все нейроны области на всю её площадь, а не среднее по срезам: иначе маленький срез весил бы столько же, сколько большой.
    Остальное — среднее по срезам, на которых область есть.
    """
    lo, hi = order.index(first) if first else 0, order.index(last) if last else len(order) - 1
    lo, hi = min(lo, hi), max(lo, hi)
    found: dict[str, list[dict]] = {}
    missing: dict[str, int] = {}
    need = ("neurons", "area_mm2") if metric == "density" else (metric,)
    for s in sections:
        if not lo <= order.index(s["level"]) <= hi:
            continue
        here: dict[str, dict] = {}
        incomplete = set()
        for r in s["regions"]:
            name = r["group"] if grouped else r["region"]
            if any(r[k] is None for k in need) or (metric == "density" and r["area_mm2"] <= 0):
                incomplete.add(name)
                continue
            q = here.setdefault(name, dict.fromkeys(need, 0.0))
            for k in need:
                q[k] += r[k]
        for name in incomplete:  # нельзя выдавать часть крупной области за целую
            missing[name] = missing.get(name, 0) + 1
            here.pop(name, None)
        for name, q in here.items():
            found.setdefault(name, []).append(q)
    out = {}
    for name, rows in found.items():
        if metric == "density":
            area = sum(r["area_mm2"] for r in rows)
            value = sum(r["neurons"] for r in rows) / area if area > 0 else None
        else:
            value = sum(r[metric] for r in rows) / len(rows)
        if name and value is not None:
            out[name] = {"value": value, "sections": len(rows)}
            if name in missing:
                out[name]["missing"] = missing[name]
    return out
