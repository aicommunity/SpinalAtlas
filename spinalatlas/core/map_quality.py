"""Технические проверки переноса. Не меняют веса или выбранный сегмент и не исправляют геометрию."""
from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path

import numpy as np
from shapely import get_coordinates
from shapely.errors import GEOSException
from shapely.geometry import shape


def checked(cfg: dict) -> bool:
    """У замороженных расчётов 0.0.1 версия проверки отсутствовала, её повтор передаёт явно."""
    return cfg.get("map_version", 1) is not None


def v2(cfg: dict) -> bool:
    """Улучшенный базовый конвейер 0.0.3 (равный априор сегментов, лог-слияние половин, ±35°, TPS v2)."""
    return (cfg.get("map_version") or 0) >= 2


def mismatch(segment: str, position: str) -> bool:
    return position.split("_", 1)[0] != segment


def manual_warning(segment: str, position: str) -> str:
    return f"Задана позиция {position}, хотя оценка по форме и параметрам среза дала {segment}. Проверяйте карту по заданной позиции"


def conflict(segment: str, position: str) -> str:
    return (f"Оценка сегмента {segment} расходится с ведущей позицией атласа {position}. "
            "Проверьте контур и диапазон или задайте позицию по протоколу.")


def valid(polygon) -> bool:
    """Проверяется объект, который пойдёт в разметку, до голосования и подсчёта площади."""
    return (polygon.geom_type in ("Polygon", "MultiPolygon") and not polygon.is_empty
            and np.isfinite(get_coordinates(polygon)).all() and polygon.is_valid and polygon.area > 0)


def invalid_region(maps: dict) -> dict | None:
    for position, regs in maps.items():
        if not regs:
            return {"position": position, "structure": "", "side": ""}
        for r in regs:
            if not valid(r["polygon"]):
                return {"position": position, "structure": r["name"], "side": r["side"]}
    return None


def geometry_reason(issue: dict) -> str:
    side = {"left": "слева", "right": "справа"}.get(issue["side"], "")
    where = " ".join(s for s in (issue["position"], issue["structure"], side) if s)
    return f"Нарушена геометрия области {where}. Проверьте совмещение и контуры, затем пересчитайте карту."


def selection_reason(result: dict) -> str:
    """Старые результаты остаются в истории. Оценивать их следует по фактической позиции измерения."""
    if result.get("map_issue") or result["level"].get("refused", True):
        return result.get("reason") or "отказ от карты: проверьте контур и уровень, затем пересчитайте"
    candidates = result.get("candidates")
    if not candidates or not isinstance(candidates, (list, dict)):
        return "нет позиции для проверки карты"
    first = next(iter(candidates))
    chosen = result.get("position")
    if first != (result.get("measurement_position") or first) or chosen and first != chosen:
        return "позиция измерения и ведущая позиция карты различаются"
    segment = result["level"].get("best_segment")
    if not segment or not isinstance(first, str):
        return "не подтверждены сегмент и позиция карты"
    if not chosen and mismatch(segment, first):
        return conflict(segment, first)
    return ""


@lru_cache(maxsize=256)
def _geometry(path: Path, size: int, modified: int, changed: int) -> tuple[frozenset[str], str]:
    seen = set()
    for feature in json.loads(path.read_text(encoding="utf-8"))["features"]:
        props = feature["properties"]
        if "candidate" not in props:
            continue
        pid = props["candidate"]
        row = dict(position=pid, structure=props["name"], side=props["side"])
        g = feature["geometry"]
        # shape замыкает открытые кольца автоматически. На диске они уже должны быть замкнуты.
        parts = [g["coordinates"]] if g["type"] == "Polygon" else g["coordinates"] if g["type"] == "MultiPolygon" else []
        if not parts or any(len(ring) < 4 or ring[0] != ring[-1] for part in parts for ring in part) or not valid(shape(g)):
            return frozenset(), geometry_reason(row)
        seen.add(pid)
    return frozenset(seen), ""


def saved_reason(result: dict, path: Path) -> str:
    """Один допуск для прежних и новых карт, без изменения сохранённых файлов."""
    if reason := selection_reason(result):
        return reason
    try:
        s = path.stat()
        seen, reason = _geometry(path, s.st_size, s.st_mtime_ns, s.st_ctime_ns)
        if reason:
            return reason
        if seen != set(result["candidates"]):
            return "позиции с контурами не совпадают с использованными для расчёта"
    except (OSError, KeyError, ValueError, TypeError, IndexError, GEOSException):
        return "не удалось проверить геометрию карты, пересчитайте срез"
    return ""
