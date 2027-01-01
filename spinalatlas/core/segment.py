"""Выделение среза, серого вещества и канала для миелиновых (пороги + нейросеть) и NeuN-срезов."""
from __future__ import annotations

import cv2
import numpy as np

from . import outline, outline_net
from .segments import BUILTIN


def _disk(r: int) -> np.ndarray:
    return cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * r + 1, 2 * r + 1))


class NotFound(ValueError):
    """На снимке нет того, что должно быть. Текст говорит человеку, что делать."""


def _largest(mask: np.ndarray, what: str = "ткань среза") -> np.ndarray:
    n, lab, st, _ = cv2.connectedComponentsWithStats(mask.astype(np.uint8))
    if n < 2:
        raise NotFound(f"на снимке не найдено: {what}. Проверьте окраску и поворот среза. Если снимок верный, обведите серое вещество вручную")
    return (lab == 1 + np.argmax(st[1:, 4])).astype(np.uint8)


def _filled(ring, f: float, shape: tuple[int, int]) -> np.ndarray:
    m = np.zeros(shape, np.uint8)
    cv2.fillPoly(m, [np.round(np.asarray(ring, float) * f).astype(np.int32)], 1)
    return m


def _simple(small: np.ndarray, cord: np.ndarray | None = None) -> dict:
    """Порог Оцу по всему снимку: верно, когда фон светлый, а белое вещество образует тёмное кольцо. Чего нет, того в ответе нет."""
    light = cv2.GaussianBlur(cv2.cvtColor(small, cv2.COLOR_BGR2LAB)[..., 0], (0, 0), 2)
    t, _ = cv2.threshold(light, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    out: dict = {"threshold": float(t)}
    try:
        if cord is None:
            white = _largest(cv2.morphologyEx((light < t).astype(np.uint8), cv2.MORPH_CLOSE, _disk(9)))
            cs, _ = cv2.findContours(white, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)
            cord = np.zeros_like(white)
            cv2.drawContours(cord, [max(cs, key=cv2.contourArea)], -1, 1, -1)
            cord = _largest(cv2.morphologyEx(cord, cv2.MORPH_OPEN, _disk(15)))
        out["cord"] = cord
        gm = ((light >= t) & (cv2.erode(cord, _disk(8)) > 0)).astype(np.uint8)
        gm = _largest(cv2.morphologyEx(gm, cv2.MORPH_OPEN, _disk(5)), "серое вещество")
        out["gm"] = gm = 1 - _largest(1 - cv2.morphologyEx(gm, cv2.MORPH_CLOSE, _disk(9)))
        out["canal"] = canal(small, gm)
    except NotFound as e:
        out["error"] = e
    return out


NOT_BUTTERFLY = "Найденный контур мало похож на бабочку, поэтому сегмент не назван. Поправьте контур серого вещества"
TWO_WAYS = "Два способа нашли серое вещество по-разному. Проверьте его контур"
SAME, SURE = 0.90, 0.50  # ниже такого совпадения двух способов контур нужно проверить; какая доля карты канала должна лежать в одном месте
CANAL_GUESSED = "Центральный канал на снимке не виден, его место рассчитано по серой спайке. Проверьте его"


def _clear(img: np.ndarray, gm: np.ndarray, at: tuple[float, float], wide: float) -> bool:
    """Похоже ли найденное пятно на просвет: крупное и заметно светлее соседей. Бледная полоска над каналом мельче и слабее."""
    if wide <= 0 or not gm.any():
        return False
    light = cv2.cvtColor(img, cv2.COLOR_BGR2LAB)[..., 0]
    inside = light[gm > 0].astype(float)
    n, lab, st, c = cv2.connectedComponentsWithStats(((light > np.percentile(inside, 97)) & (gm > 0)).astype(np.uint8))
    if n < 2:
        return False
    spot = (lab == 1 + int(np.argmin(np.hypot(*(c[1:] - at).T)))).astype(np.uint8)
    near = (cv2.dilate(spot, _disk(max(5, int(0.03 * wide)))) > 0) & (cv2.dilate(spot, _disk(4)) == 0) & (gm > 0)
    if not near.any():
        return True
    noise = 1.48 * np.median(np.abs(inside - np.median(inside))) + 1e-6
    return float(spot.sum() / wide ** 2 * 1e4 * (light[spot > 0].mean() - np.median(light[near])) / noise) > 2


def _automatic(small: np.ndarray, edge: np.ndarray | None = None, atlas_dir: str = BUILTIN, *, trim_tongue: bool = False, adaptive: bool = False) -> dict:
    """Контуры, которые нашла программа. edge — край среза, если его обвёл человек. Прежний способ остаётся первым: если его ответ похож на бабочку, берётся он."""
    a = _simple(small, edge)
    if trim_tongue and "gm" in a and "cord" in a:
        wide = outline.width(a["cord"])
        if wide > 0:
            trimmed = outline.no_tongue(a["gm"], 0.07 * wide)
            if trimmed.any():
                a = {**a, "gm": trimmed, "canal": canal(small, trimmed)}
    metric = "iou_stretch" if adaptive else "iou_shape"
    j = outline.judge(a["gm"], a["cord"], atlas_dir, metric=metric) if "gm" in a else None
    if outline.good(j, adaptive=adaptive) and outline.in_place(a["canal"], j, wide := outline.width(a["cord"])):
        if _clear(small, a["gm"], a["canal"], wide):
            return a
        seen = outline.canal(small, a["gm"], j, wide)
        return a | {"canal": seen or j["canal"], "seen": seen is not None, "doubts": [] if seen else [CANAL_GUESSED]}
    b = outline.find(small, edge, atlas_dir, adaptive=adaptive)
    if b is not None and outline.good(b["judge"], adaptive=adaptive):
        return {"threshold": a["threshold"], "cord": b["cord"], "gm": b["gm"], "canal": b["canal"], "seen": b["seen"], "doubts": [] if b["seen"] else [CANAL_GUESSED]}
    if outline.possible(j, adaptive=adaptive):  # не бабочка, но и не клочок: срез лежит боком, порван или обрезан. Канал здесь не угадываем
        return a | {"doubts": [NOT_BUTTERFLY]}
    if b is not None:
        return {"threshold": a["threshold"], "cord": b["cord"], "gm": b["gm"], "canal": b["canal"] if b["seen"] else None, "doubts": [NOT_BUTTERFLY]}
    raise a.get("error") or NotFound("серое вещество не найдено: то, что на него похоже, занимает слишком малую или слишком большую часть среза. "
                                     "Проверьте окраску и поворот. Если снимок верный, обведите серое вещество вручную")


def _by_both(small: np.ndarray, edge: np.ndarray | None, first: str, atlas_dir: str = BUILTIN, *, trim_tongue: bool = False, adaptive: bool = False) -> dict:
    """Два способа рядом: порогами яркости и сетью. first — чей ответ берётся, пока он похож на бабочку; второй его заменяет, если не похож, и показывает места, где ответу верить нельзя."""
    try:
        old = _automatic(small, edge, atlas_dir, trim_tongue=trim_tongue, adaptive=adaptive) if (trim_tongue or adaptive) else _automatic(small, edge, atlas_dir)
        error = None
    except NotFound as e:
        old, error = None, e
    n = outline_net.find(small)
    if n is not None and edge is not None:
        n |= {"cord": edge, "gm": n["gm"] & edge}
    if n is not None and trim_tongue:
        wide = outline.width(n["cord"])
        if wide > 0:
            trimmed = outline.no_tongue(n["gm"], 0.07 * wide)
            if trimmed.any():
                n = {**n, "gm": trimmed}
    metric = "iou_stretch" if adaptive else "iou_shape"
    j = outline.judge(n["gm"], n["cord"], atlas_dir, metric=metric) if n is not None else None
    if not outline.good(j, adaptive=adaptive):
        if old is None:
            raise error
        return old
    whole = old is not None and NOT_BUTTERFLY not in old.get("doubts", [])
    doubts = [TWO_WAYS] if whole and 2 * float((old["gm"] & n["gm"]).sum()) < SAME * float(old["gm"].sum() + n["gm"].sum()) else []
    if whole and first == "rules":
        prefer_net = False
        if adaptive and doubts:
            # При существенном расхождении (Dice < 0.90) Otsu чаще обрезает бледные рога:
            # если нейросеть прошла проверку бабочки и не уступает по симметрии, берём её контур с сохранением TWO_WAYS.
            old_j = outline.judge(old["gm"], old["cord"], atlas_dir, metric=metric)
            prefer_net = old_j is None or j["same"] >= old_j["same"] - 0.02
        if not prefer_net:
            return old | {"doubts": old.get("doubts", []) + doubts}
    wide = outline.width(n["cord"])
    at, seen = n["canal"], n["sure"] >= SURE and outline.in_place(n["canal"], j, wide)
    if not seen:
        found = outline.canal(small, n["gm"], j, wide)
        at, seen = found or j["canal"], found is not None
    return {"threshold": old["threshold"] if old else 0.0, "cord": n["cord"], "gm": n["gm"], "canal": at, "seen": seen, "doubts": doubts + ([] if seen else [CANAL_GUESSED])}


def myelin(img: np.ndarray, width: int = 1047, gray=None, center=None, edge=None, how: str = "rules", *, atlas_dir: str = BUILTIN, trim_tongue: bool = False, adaptive: bool = False) -> dict:
    """Контуры на уменьшенном снимке. Радиусы заданы для ширины 1047 px.

    gray — край серого вещества, обведённый человеком, center — указанный им канал,
    edge — обведённый им край среза; всё в пикселях снимка. doubts — в чём программа не уверена.
    how — чем искать: rules — порогами яркости, как в прежних сборках; checked — ими же, а сеть проверяет и заменяет, если бабочки не вышло; net — сетью, а пороги проверяют её.
    """
    f = width / img.shape[1]
    small = cv2.resize(img, None, fx=f, fy=f, interpolation=cv2.INTER_AREA)
    shape = small.shape[:2]
    cord = _filled(edge, f, shape) if edge is not None else None
    if gray is not None and cord is not None:
        # Оба контура заданы вручную: не тратим 12 проходов U-Net впустую.
        own = {"cord": cord, "gm": None, "canal": None, "threshold": 0.0}
    else:
        try:
            if gray is not None:
                # Нужен только наружный контур среза — быстрые пороги без 12 проходов U-Net.
                own = _automatic(small, cord, atlas_dir, trim_tongue=trim_tongue, adaptive=adaptive) if (trim_tongue or adaptive) else _automatic(small, cord, atlas_dir)
            elif how == "rules":
                own = _automatic(small, cord, atlas_dir, trim_tongue=trim_tongue, adaptive=adaptive) if (trim_tongue or adaptive) else _automatic(small, cord, atlas_dir)
            else:
                own = _by_both(small, cord, "net" if how == "net" else "rules", atlas_dir, trim_tongue=trim_tongue, adaptive=adaptive)
        except NotFound:
            if gray is None:
                raise
            own = {"cord": outline.tissue(small, adaptive=adaptive) if cord is None else cord, "gm": None, "canal": None, "threshold": 0.0}
    out = {"cord": own["cord"], "gm": own["gm"], "canal": own["canal"], "scale": f, "threshold": own["threshold"], "auto": own["gm"],
           "canal_seen": own.get("seen", True), "doubts": own.get("doubts", [])}
    if gray is not None:
        out["gm"] = gm = _filled(gray, f, shape)
        out["cord"] = np.maximum(out["cord"], gm)  # обведённое человеком серое вещество не может лежать вне среза
        out["doubts"] = []
        if center is None:
            out |= _canal_in(small, gm, out["cord"], atlas_dir)
    if center is not None:
        out |= {"canal": tuple(float(v) * f for v in center), "canal_seen": True, "doubts": [d for d in out["doubts"] if d != CANAL_GUESSED]}
    return out


def _canal_in(small: np.ndarray, gm: np.ndarray, cord: np.ndarray, atlas_dir: str = BUILTIN) -> dict:
    """Канал внутри серого вещества, обведённого человеком."""
    at, j = canal(small, gm), outline.judge(gm, cord, atlas_dir)
    wide = outline.width(cord)
    if j is None or (outline.in_place(at, j, wide) and _clear(small, gm, at, wide)):
        return {"canal": at, "canal_seen": at is not None}
    if seen := outline.canal(small, gm, j, wide):
        return {"canal": seen, "canal_seen": True}
    return {"canal": j["canal"], "canal_seen": False, "doubts": [CANAL_GUESSED]}


def canal(img: np.ndarray, gm: np.ndarray) -> tuple[float, float] | None:
    """Просвет канала: самая светлая округлая область у оси симметрии серого вещества."""
    m = cv2.moments(gm, True)
    if m["m00"] <= 0:
        return None
    cx = m["m10"] / m["m00"]
    xs = np.where(gm.any(0))[0]
    if not len(xs):
        return None
    half = 0.05 * (xs.max() - xs.min())
    light = cv2.cvtColor(img, cv2.COLOR_BGR2LAB)[..., 0]
    inside = light[gm > 0]
    n, _, st, c = cv2.connectedComponentsWithStats(((light > np.percentile(inside, 97)) & (gm > 0)).astype(np.uint8))
    best, score = None, 0.0
    for i in range(1, n):
        x, y, w, h, area = st[i]
        if w <= 0 or h <= 0 or abs(c[i][0] - cx) > half or area < 2e-4 * gm.sum():
            continue
        s = area * area / (w * h) / max(w / h, h / w)  # крупная, компактная и не вытянутая
        if s > score:
            best, score = (float(c[i][0]), float(c[i][1])), s
    return best


def neun(cells: np.ndarray, shape: tuple[int, int], width: int = 900, *, cloud_relative: bool = True) -> dict:
    """Серое вещество на NeuN по расположению клеток: белое вещество от него по цвету почти не отличается.

    cells — центры клеток (x, y) в пикселях снимка, shape — его размер. Каждая клетка охватывает круг с радиусом
    около расстояния до соседей: в плотном дорсальном роге он мал, в вентральном велик. Одиночки отбрасываются.
    При cloud_relative=True радиусы зависят от размаха облака клеток, а не от ширины пустых полей кадра.
    """
    from scipy.spatial import cKDTree
    if len(cells) < 7:
        raise NotFound("слишком мало клеток для построения контура серого вещества (нужно хотя бы 7)")
    pts = np.asarray(cells, float)
    f = width / shape[1]
    if cloud_relative:
        span_x = float(np.percentile(pts[:, 0], 98) - np.percentile(pts[:, 0], 2))
        span_y = float(np.percentile(pts[:, 1], 98) - np.percentile(pts[:, 1], 2))
        cloud_px = max(span_x, span_y, 1.0)
        # Если ткань занимает малую часть панорамы с большими полями стекла, масштаб решётки задаём по облаку клеток.
        if cloud_px * f < 0.45 * width:
            f = min(2400.0 / max(shape[0], shape[1], 1), (0.65 * width) / cloud_px)
        ref_span = max(cloud_px * f, 100.0)
    else:
        ref_span = float(width)
    h, w = max(1, round(shape[0] * f)), max(1, round(shape[1] * f))
    p = pts * f
    d = cKDTree(p).query(p, 7)[0]
    alone = d[:, 3] > 0.085 * ref_span if cloud_relative else d[:, 3] > 0.075 * width
    if not (~alone).any():
        raise NotFound("клетки расположены слишком разреженно для автоматического контура: обведите серое вещество вручную")
    lo_r = 0.014 * ref_span if cloud_relative else 0.012 * width
    hi_r = 0.085 * ref_span if cloud_relative else 0.075 * width
    r = np.clip(d[:, 6], lo_r, hi_r)
    k_close = max(4, round(10 * ref_span / width)) if cloud_relative else 10
    k_close2 = max(6, round(14 * ref_span / width)) if cloud_relative else 14
    k_open = max(3, round(6 * ref_span / width)) if cloud_relative else 6
    pad = max(80, int(np.ceil(hi_r)) + k_close2 + 8)
    m = np.zeros((h + 2 * pad, w + 2 * pad), np.uint8)
    for (x, y), q in zip(p[~alone], r[~alone]):
        cv2.circle(m, (int(x) + pad, int(y) + pad), int(np.ceil(q)), 1, -1)
    m = _largest(cv2.morphologyEx(m, cv2.MORPH_CLOSE, _disk(k_close)))
    m = 1 - _largest(1 - m)
    # круги выступают за крайние клетки: снимаем местную половину радиуса
    near = np.full(m.shape, 0, np.float32)
    for (x, y), q in sorted(zip(map(tuple, p[~alone]), r[~alone]), key=lambda t: -t[1]):
        cv2.circle(near, (int(x) + pad, int(y) + pad), int(np.ceil(q)), float(q), -1)
    depth = cv2.distanceTransform(m, cv2.DIST_L2, 5)
    m = ((m > 0) & (depth > 0.6 * cv2.GaussianBlur(near, (0, 0), 5))).astype(np.uint8)
    m = _largest(cv2.morphologyEx(cv2.morphologyEx(m, cv2.MORPH_CLOSE, _disk(k_close2)), cv2.MORPH_OPEN, _disk(k_open)))
    return {"gm": m[pad:-pad, pad:-pad], "scale": f}
