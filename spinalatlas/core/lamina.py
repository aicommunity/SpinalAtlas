"""Оцифровка пластин и ядер: притягивание линий к пунктиру схемы и сборка областей с общими границами.

Правка хранится в atlas_edits/<позиция>.json: линии и подписи в мм, в системе координат атласа.
Условные линии (virtual) — это границы, которых в атласе нет: они замыкают области, не разделённые автором.
Имя «?» означает, что область в атласе не подписана.
Области собираются из линий заново, поэтому соседние пластины не имеют ни щелей, ни перекрытий.
"""
from __future__ import annotations

import json
from pathlib import Path

import cv2
import numpy as np
from shapely.geometry import LineString, Point, Polygon, mapping
from shapely.ops import nearest_points, polygonize, unary_union
from skimage.graph import route_through_array

from . import atlas
from .paths import resolve

LAMINAE = ["I", "II", "III", "IV", "V", "VI", "VII", "VIII", "IX", "X"]
UNNAMED = "?"
NUCLEI = ["CN", "IML", "IMM", "CoN", "CCN", "CDN", "LCN", "SPN", "ON", "DGC"]
JOIN_MM = 0.06  # конец линии ближе этого расстояния к контуру или другой линии считается примкнувшим
MIN_FACE_MM2 = 5e-4
FIELDS = ("id", "status", "lines", "virtual", "labels")
DIGITS = 6  # знаков после запятой в файле, мм
SLIVER_MM2 = 2e-3  # осколок без подписи там, где линии сходятся; присоединяется к соседу


def to_px(xy, pos: dict) -> np.ndarray:
    """мм -> (строка, столбец) на странице атласа."""
    xy = np.asarray(xy, float)
    return np.c_[pos["zero_px"] - xy[:, 1] / pos["mm_per_px"], pos["mid_px"] - xy[:, 0] / pos["mm_per_px"]]


def to_mm(rc, pos: dict) -> np.ndarray:
    rc = np.asarray(rc, float)
    return np.c_[(pos["mid_px"] - rc[:, 1]) * pos["mm_per_px"], (pos["zero_px"] - rc[:, 0]) * pos["mm_per_px"]]


def cost_map(page: np.ndarray) -> np.ndarray:
    """Дёшево идти по тёмному пунктиру, разрывы между штрихами перекрываются размытием."""
    # Сплошной контур и сетка — большие связные линии. Идти по ним дорого, пересечь можно
    n, lab, st, _ = cv2.connectedComponentsWithStats((page < 160).astype(np.uint8))
    solid = np.isin(lab, [i for i in range(1, n) if max(st[i, 2], st[i, 3]) > 120]).astype(np.uint8)
    solid = cv2.dilate(solid, np.ones((3, 3), np.uint8)) > 0
    page = np.where(solid, 226, page)
    dark = np.clip((200 - page.astype(np.float32)) / 120, 0, 1)
    near = cv2.GaussianBlur(dark, (0, 0), 3)
    ink = np.maximum(dark, np.clip(near / 0.25, 0, 1) * 0.6)
    return 0.03 + (1 - ink) ** 2 + 1.5 * solid


def snap(clicks: np.ndarray, cost: np.ndarray, closed: bool = False) -> np.ndarray:
    """Путь наименьшей стоимости через точки (строка, столбец)."""
    p = np.round(np.asarray(clicks)).astype(int)
    if closed:
        p = np.vstack([p, p[:1]])
    out = [p[:1].astype(float)]
    for a, b in zip(p[:-1], p[1:]):
        lo = np.maximum(np.minimum(a, b) - 25, 0)
        hi = np.minimum(np.maximum(a, b) + 26, cost.shape)
        path, _ = route_through_array(cost[lo[0]:hi[0], lo[1]:hi[1]], a - lo, b - lo, fully_connected=True, geometric=True)
        # Упрощение по участкам: замкнутую линию целиком алгоритм Дугласа-Пекера схлопывает
        if len(path) > 1:
            out.append(np.array(LineString(np.array(path, float) + lo).simplify(0.7).coords)[1:])
    return np.vstack(out)


def _attach(line: LineString, edge, others) -> LineString:
    """Дотягивает свободные концы до ближайшей границы и чуть за неё, чтобы область замкнулась."""
    c = [np.array(q) for q in line.coords]
    if np.allclose(c[0], c[-1]):
        return line
    for end, at in ((0, 0), (-1, len(c))):
        # Сначала внешний контур: иначе концы, сошедшиеся у края в одной точке, до него не дотянутся
        for target in (edge, others):
            q = np.array(nearest_points(target, Point(c[end]))[0].coords[0]) if not target.is_empty else np.full(2, np.inf)
            d = np.linalg.norm(q - c[end])
            if d < JOIN_MM:
                break
        if 1e-9 < d < JOIN_MM:
            c.insert(at if end == 0 else len(c), q + (q - c[end]) / d * 1e-4)
    return LineString(c)


def faces(gray: Polygon, lines: list[np.ndarray]) -> list[Polygon]:
    ls = [LineString(q) for q in lines if len(q) > 1]
    fixed = [_attach(q, gray.exterior, unary_union(ls[:i] + ls[i + 1:])) for i, q in enumerate(ls)]
    return [f for f in polygonize(unary_union([gray.exterior, *fixed])) if gray.contains(f.representative_point()) and f.area > MIN_FACE_MM2]


def regions(gray: Polygon, lines: list[np.ndarray], labels: list[tuple[str, tuple[float, float]]], sliver: float = SLIVER_MM2) -> tuple[list[dict], list[str]]:
    """Области с именами и список проблем: без имени, с двумя именами, подпись вне областей.

    sliver — область без подписи меньше этой площади, мм², отходит соседу.
    """
    fs, names, problems = faces(gray, lines), {}, []
    for name, xy in labels:
        k = next((i for i, f in enumerate(fs) if f.contains(Point(xy))), None)
        if k is None:
            problems.append(f"подпись {name} не попала ни в одну область")
        else:
            names.setdefault(k, set()).add(name)
    for k in [k for k, f in enumerate(fs) if k not in names and f.area < sliver]:
        near = max((j for j in range(len(fs)) if j != k and fs[j] is not None),
                   key=lambda j: fs[j].buffer(1e-6).intersection(fs[k].exterior).length, default=None)
        if near is None:
            continue
        merged = unary_union([fs[near].buffer(1e-6), fs[k].buffer(1e-6)]).buffer(-1e-6)
        if merged.geom_type == "Polygon":
            fs[near], fs[k] = merged, None
    names = {sum(f is not None for f in fs[:k]): v for k, v in names.items()}
    fs = [f for f in fs if f is not None]
    for k, f in enumerate(fs):
        at = f.representative_point()
        if k not in names:
            problems.append(f"область без имени у ({at.x:.2f}; {at.y:.2f}) мм, {f.area:.3f} мм²")
        elif len(names[k]) > 1:
            problems.append(f"в одной области подписи {', '.join(sorted(names[k]))}: граница не замкнута")
    lost = gray.area - sum(f.area for f in fs)
    if gray.area > 0 and lost > 0.01 * gray.area:
        problems.append(f"не покрыто областями {100 * lost / gray.area:.1f} % серого вещества")
    return [{"name": "/".join(sorted(names.get(k, {"?"}))), "polygon": f} for k, f in enumerate(fs)], problems


def edit_path(pid: str):
    """Правка пользователя. Встроенная обводка при этом остаётся нетронутой."""
    return resolve("atlas_edits") / f"{pid}.json"


def load_edit(pid: str) -> dict:
    p = edit_path(pid)
    if not p.exists():
        p = resolve("pkg:atlas/edits") / p.name
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else {"id": pid, "status": "", "lines": [], "virtual": [], "labels": []}


def save(pid: str, pos: dict, lines: list[np.ndarray], labels: list, status: str,
         virtual: list[np.ndarray] = (), extra: dict | None = None, folder=None) -> list[str]:
    """Сохраняет правку и пересобирает области позиции. Возвращает список проблем."""
    # Области собираются из тех же округлённых чисел, что записаны в файл: повторная сборка даёт тот же результат
    lines, virtual = ([np.round(np.asarray(q, float), DIGITS) for q in k] for k in (lines, virtual))
    labels = [(n, tuple(round(float(v), DIGITS) for v in xy)) for n, xy in labels]
    regs, problems = regions(pos["gray_matter"], [*lines, *virtual], labels)
    p = edit_path(pid) if folder is None else folder / "edits" / f"{pid}.json"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps({"id": pid, "status": status, **(extra or {}), "lines": [q.tolist() for q in lines],
                             "virtual": [q.tolist() for q in virtual],
                             "labels": [[n, list(xy)] for n, xy in labels]},
                            ensure_ascii=False, indent=1), encoding="utf-8")
    v = unary_union([LineString(q) for q in virtual]) if len(virtual) else LineString()
    feats = [{"type": "Feature", "geometry": mapping(r["polygon"]),
              "properties": {"name": r["name"], "level": "A2" if r["name"] in LAMINAE else "A3", "origin": "atlas", "status": status,
                             "virtual_border": bool(r["polygon"].exterior.intersection(v.buffer(1e-3)).length > 0.01)}} for r in regs]
    out = p.parent.parent / "regions" / f"{pid}.geojson" if folder is not None else p.parent / "regions" / f"{pid}.geojson"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps({"type": "FeatureCollection", "features": feats}, ensure_ascii=False), encoding="utf-8")
    return problems


def rebuild(folder=None) -> dict[str, list[str]]:
    """Собирает области заново по сохранённым линиям. Нужно после изменения контура A0. folder — папка атласа, иначе правки пользователя."""
    at = atlas.load(str(folder)) if (folder is not None and (Path(folder) / "atlas.json").is_file()) else atlas.load()
    out = {}
    for p in sorted((resolve("atlas_edits") if folder is None else folder / "edits").glob("*.json")):
        e = json.loads(p.read_text(encoding="utf-8"))
        out[p.stem] = save(p.stem, at[p.stem], [np.array(q) for q in e["lines"]], [(n, tuple(xy)) for n, xy in e["labels"]],
                           e["status"], [np.array(q) for q in e["virtual"]], {k: v for k, v in e.items() if k not in FIELDS}, folder)
    return out


def page_image(pos: dict) -> np.ndarray:
    return next(p.image for p in atlas.plates([pos["id"]]))
