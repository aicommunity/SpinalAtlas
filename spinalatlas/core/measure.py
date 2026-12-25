"""Площади и плотности. Считаются, только если масштаб снимка известен: без него в результате нет ни мм², ни плотностей."""
from __future__ import annotations


def mm2(area_px: float, um_per_px: float) -> float:
    return area_px * (um_per_px / 1000) ** 2


def add(rows: list[dict], share: str, gray_px: float, um_per_px: float | None, count: str | None = None) -> dict:
    """Дописывает строкам областей площадь и плотность. share — имя поля с долей серого вещества."""
    if not um_per_px:
        return {}
    total = mm2(gray_px, um_per_px)
    for r in rows:
        r["area_mm2"] = r[share] * total
        if count is not None:
            r["density_per_mm2"] = r[count] / r["area_mm2"] if r["area_mm2"] > 0 else None
    return {"gray_mm2": total, "um_per_px": um_per_px}
