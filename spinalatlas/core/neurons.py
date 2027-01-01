"""Нейроны: совмещение панорам, детекция, объединение масок Cellpose/StarDist и сопоставление с разметкой."""
from __future__ import annotations

import cv2
import numpy as np


def shrink(img: np.ndarray, f: float) -> np.ndarray:
    return cv2.resize(img, None, fx=f, fy=f, interpolation=cv2.INTER_AREA)


def valid_area(img: np.ndarray, margin: int = 12) -> np.ndarray:
    """Кадр без чёрных и белых полей склейки. Поля — большие области чистого цвета, а не отдельные тёмные клетки."""
    empty = ((img.max(2) <= 12) | (img.min(2) >= 250)).astype(np.uint8)
    n, lab, st, _ = cv2.connectedComponentsWithStats(empty)
    big = np.isin(lab, [i for i in range(1, n) if st[i, 4] > 2e-3 * empty.size])
    ok = cv2.copyMakeBorder((~big).astype(np.uint8), 1, 1, 1, 1, cv2.BORDER_CONSTANT, value=0)
    return cv2.erode(ok, np.ones((2 * margin + 1,) * 2, np.uint8))[1:-1, 1:-1] > 0


def register(a: np.ndarray, b: np.ndarray, tol: float = 5.0) -> dict:
    """Подобие a -> b по SIFT и RANSAC."""
    cv2.setRNGSeed(0)
    sift = cv2.SIFT_create(8000)
    (ka, da), (kb, db) = (sift.detectAndCompute(cv2.cvtColor(x, cv2.COLOR_BGR2GRAY), None) for x in (a, b))
    good = [p for p, q in cv2.BFMatcher().knnMatch(da, db, k=2) if p.distance < 0.75 * q.distance]
    src = np.float32([ka[m.queryIdx].pt for m in good])
    dst = np.float32([kb[m.trainIdx].pt for m in good])
    t, inl = cv2.estimateAffinePartial2D(src, dst, ransacReprojThreshold=tol)
    return {"matrix": t, "matches": len(good), "inliers": int(inl.sum()),
            "scale": float(np.hypot(t[0, 0], t[1, 0])), "rotation_deg": float(np.degrees(np.arctan2(t[1, 0], t[0, 0])))}


def count_dark(img: np.ndarray, area: np.ndarray, threshold: float, min_px: int = 12) -> int:
    """Число тёмных пятен относительно сглаженного фона, центр которых лежит в area."""
    g = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    bg = cv2.resize(cv2.medianBlur(shrink(g, 0.25), 51), (g.shape[1], g.shape[0])).astype(np.float32)
    d = cv2.GaussianBlur(bg - g.astype(np.float32), (0, 0), 1)
    _, _, st, c = cv2.connectedComponentsWithStats((d > threshold).astype(np.uint8))
    c = np.round(c[1:]).astype(int)
    return int(((st[1:, 4] >= min_px) & area[c[:, 1], c[:, 0]]).sum())


def darkness(img: np.ndarray) -> np.ndarray:
    """Насколько пиксель темнее местного фона. Фон — высокая доля яркости в крупном окне, крупные клетки его не портят."""
    g = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    s = shrink(g, 0.1)
    s = cv2.copyMakeBorder(s, 15, 15, 15, 15, cv2.BORDER_REFLECT)
    bg = cv2.morphologyEx(cv2.medianBlur(s, 3), cv2.MORPH_CLOSE, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (15, 15)))
    bg = cv2.GaussianBlur(bg.astype(np.float32), (0, 0), 6)[15:-15, 15:-15]
    return cv2.resize(bg, (g.shape[1], g.shape[0]), interpolation=cv2.INTER_CUBIC) - g


def detect_hsv(img: np.ndarray, v_max: int, s_min: int, min_area: int) -> np.ndarray:
    """Метод 2015 года: глобальные пороги HSV, каждая связная область — один нейрон. Тон не ограничен: окраска одна."""
    h = cv2.cvtColor(img, cv2.COLOR_BGR2HSV)
    m = ((h[..., 2] <= v_max) & (h[..., 1] >= s_min)).astype(np.uint8)
    return _relabel(cv2.connectedComponents(m)[1], min_area)


def contrast(img: np.ndarray, area: np.ndarray | None = None, dark: np.ndarray | None = None) -> float:
    """Насколько самые тёмные клетки темнее фона. Делает порог сравнимым между снимками разной яркости и склейки."""
    d = shrink(darkness(img) if dark is None else dark, 0.25)
    return float(np.percentile(d if area is None else d[shrink(area.astype(np.uint8), 0.25) > 0], 99.5))


def detect_classic(img: np.ndarray, threshold: float, opening: int, split: float, min_radius: float, min_area: int, scale: float = 100.0) -> np.ndarray:
    """threshold — доля контраста снимка scale; min_radius — наибольшая полутолщина клетки, тоньше только отростки.

    Местный фон, удаление отростков, разделение слипшихся клеток водоразделом по карте расстояний."""
    from skimage.morphology import reconstruction
    from skimage.segmentation import watershed
    d = cv2.GaussianBlur(darkness(img), (0, 0), 1.5)
    m = (d > threshold * scale).astype(np.uint8)
    m = cv2.morphologyEx(m, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * opening + 1,) * 2))
    dist = cv2.GaussianBlur(cv2.distanceTransform(m, cv2.DIST_L2, 5), (0, 0), 1.5)
    # относительная глубина: у крупной клетки допустимы более глубокие вмятины
    rel = np.log(np.maximum(dist, 0.5))
    # вершины, возвышающиеся над седловиной не меньше чем на split
    top = rel - reconstruction(rel - split, rel) >= split * 0.999
    seeds = cv2.connectedComponents((top & (m > 0)).astype(np.uint8))[1]
    return _relabel(drop_thin(watershed(-dist, seeds, mask=m > 0), min_radius), min_area)


def drop_thin(lab: np.ndarray, min_radius: float) -> np.ndarray:
    """Убирает объекты, которые нигде не толще 2*min_radius."""
    if min_radius <= 0:
        return lab
    dist = cv2.distanceTransform((lab > 0).astype(np.uint8), cv2.DIST_L2, 5)
    keep = np.zeros(lab.max() + 1, lab.dtype)
    thick = lab[dist >= min_radius]
    keep[thick] = thick
    return keep[lab]


def _relabel(lab: np.ndarray, min_area: int) -> np.ndarray:
    n = np.bincount(lab.ravel())
    keep = n >= min_area
    keep[0] = False
    return np.where(keep, np.cumsum(keep), 0)[lab].astype(np.int32)


def centers(lab: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Центры (x, y) и площади объектов."""
    xy, n, _ = labeled_centers(lab)
    return xy, n


def labeled_centers(lab: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Центры, площади и исходные номера. В старых масках не все номера представлены."""
    ys, xs = np.nonzero(lab)
    if not len(ys):
        return np.zeros((0, 2), float), np.zeros(0, np.int64), np.zeros(0, np.int64)
    vals = lab[ys, xs]
    counts = np.bincount(vals)
    ids = np.flatnonzero(counts[1:]) + 1
    n = counts[ids]
    sx = np.bincount(vals, weights=xs.astype(np.float64))[ids]
    sy = np.bincount(vals, weights=ys.astype(np.float64))[ids]
    return np.c_[sx / n, sy / n], n, ids


def match(lab: np.ndarray, points: np.ndarray, sure: np.ndarray, tol: float = 15.0) -> dict:
    """Сопоставление один к одному. Точка принадлежит объекту, если лежит в нём или ближе tol к его центру.

    Спорные точки не считаются: найденный на такой точке объект — не ошибка, не найденный — не пропуск.
    """
    c, _, ids = labeled_centers(lab)
    if not len(c) or not len(points):
        return {"tp": 0, "fp": len(c), "fn": int(sure.sum())}
    xy = np.clip(np.round(points).astype(int), 0, np.array(lab.shape[::-1]) - 1)
    i, j = pairs(c, points, sure, tol, lab[xy[:, 1], xy[:, 0]][None] == ids[:, None])
    tp = int(sure[j].sum())
    return {"tp": tp, "fp": len(c) - len(i), "fn": int(sure.sum()) - tp}


def pairs(c: np.ndarray, points: np.ndarray, sure: np.ndarray, tol: float, inside: np.ndarray | None = None) -> tuple[np.ndarray, np.ndarray]:
    """Номера клеток и точек, которые соответствуют друг другу. inside — лежит ли точка внутри самой клетки.

    Разреженное сопоставление через cKDTree и связные компоненты двудольного графа: результат математически
    совпадает с плотной задачей о назначениях, но не требует O(N*M) памяти на больших панорамах.
    """
    from collections import deque

    from scipy.optimize import linear_sum_assignment
    from scipy.spatial import cKDTree

    if not len(c) or not len(points):
        return np.zeros(0, int), np.zeros(0, int)
    c = np.asarray(c, float)
    points = np.asarray(points, float)
    sure = np.asarray(sure, bool)

    # Строим разреженные допустимые рёбра (клетка i, точка j)
    edges_i: dict[int, set[int]] = {}
    edges_j: dict[int, set[int]] = {}
    tree = cKDTree(points)
    for i, js in enumerate(tree.query_ball_point(c, tol)):
        if js:
            edges_i[i] = set(js)
            for j in js:
                edges_j.setdefault(j, set()).add(i)
    if inside is not None:
        in_i, in_j = np.nonzero(inside)
        for i, j in zip(in_i.tolist(), in_j.tolist()):
            edges_i.setdefault(i, set()).add(j)
            edges_j.setdefault(j, set()).add(i)

    if not edges_i:
        return np.zeros(0, int), np.zeros(0, int)

    out_i: list[int] = []
    out_j: list[int] = []
    visited_i: set[int] = set()
    for start_i in sorted(edges_i):
        if start_i in visited_i:
            continue
        comp_i: list[int] = []
        comp_j: set[int] = set()
        queue: deque[int] = deque([start_i])
        visited_i.add(start_i)
        while queue:
            u = queue.popleft()
            comp_i.append(u)
            for v in edges_i[u]:
                if v not in comp_j:
                    comp_j.add(v)
                    for nxt in edges_j[v]:
                        if nxt not in visited_i:
                            visited_i.add(nxt)
                            queue.append(nxt)
        ci = np.array(sorted(comp_i), int)
        cj = np.array(sorted(comp_j), int)
        d = np.linalg.norm(c[ci, None] - points[None, cj], axis=2)
        ok = d <= tol if inside is None else (d <= tol) | inside[np.ix_(ci, cj)]
        cost = np.where(ok, d - 1e3 - 1e3 * sure[cj][None], 0.0)
        ri, rj = linear_sum_assignment(cost)
        good = ok[ri, rj]
        out_i.extend(ci[ri[good]].tolist())
        out_j.extend(cj[rj[good]].tolist())

    if not out_i:
        return np.zeros(0, int), np.zeros(0, int)
    order = np.argsort(out_i)
    return np.asarray(out_i, int)[order], np.asarray(out_j, int)[order]


def by_areas(c: np.ndarray, marked: list[dict], areas: list[dict], tol: float = 15.0,
             labels: np.ndarray | None = None, ids: np.ndarray | None = None) -> dict:
    """Насколько найденные клетки c совпали с разметкой человека внутри участков, которые он разметил целиком.

    Клетки ищутся и чуть за краем участка: иначе пара, разделённая его границей, считалась бы и пропуском, и ошибкой.
    Если передана карта масок labels (и соответствующие номера ids), точка внутри тела крупной клетки тоже засчитывается.
    """
    pts, sure = np.array([[p["x"], p["y"]] for p in marked], float).reshape(-1, 2), np.array([p["sure"] for p in marked], bool)
    if labels is not None and ids is None:
        ids = np.arange(1, len(c) + 1, dtype=np.int64)
    pt_lab = None
    if labels is not None and len(pts):
        xy_i = np.clip(np.round(pts).astype(int), 0, np.array(labels.shape[::-1]) - 1)
        pt_lab = labels[xy_i[:, 1], xy_i[:, 0]]
    rows, missed, extra = [], [], []
    for a in areas:
        def within(q, by=0.0, a=a):
            return (q[:, 0] >= a["x"] - by) & (q[:, 0] < a["x"] + a["width"] + by) & (q[:, 1] >= a["y"] - by) & (q[:, 1] < a["y"] + a["height"] + by)
        k, n = np.where(within(c, tol))[0], np.where(within(pts, tol))[0]
        inside = (pt_lab[n][None] == ids[k][:, None]) if (pt_lab is not None and ids is not None and len(k) and len(n)) else None
        i, j = pairs(c[k], pts[n], sure[n], tol, inside=inside)
        real = np.zeros(len(pts), bool)
        real[n[j]] = True
        paired = np.zeros(len(c), bool)
        paired[k[i]] = True
        lost, wrong = within(pts) & sure & ~real, within(c) & ~paired
        rows.append({"name": a["name"], "tp": int((within(pts) & sure & real).sum()), "fp": int(wrong.sum()), "fn": int(lost.sum())})
        missed += pts[lost].tolist()
        extra += c[wrong].tolist()
    return {"areas": [{**r, **score([r])} for r in rows], "total": score(rows) | {k: sum(r[k] for r in rows) for k in ("tp", "fp", "fn")}, "missed": missed, "extra": extra}


def score(rows: list[dict]) -> dict:
    tp, fp, fn = (sum(r[k] for r in rows) for k in ("tp", "fp", "fn"))
    return {"precision": tp / max(tp + fp, 1), "recall": tp / max(tp + fn, 1), "f1": 2 * tp / max(2 * tp + fp + fn, 1), "n": tp + fn}


def combine(
    main: np.ndarray,
    extra: np.ndarray,
    dark: np.ndarray,
    scale: float,
    min_dark: float,
    overlap: float,
    *,
    split_merged: bool = False,
    split_cover: float = 0.5,
    split_min_coverage: float = 0.45,
) -> tuple[np.ndarray, np.ndarray]:
    """Маски main, дополненные объектами extra там, где main ничего не нашёл. Возвращает маски и источник (0 — main, 1 — extra).

    min_dark — отсев светлых объектов (доля контраста снимка): сеть иногда обводит просвет между клетками.
    overlap — объект extra добавляется, если main занимает меньше этой доли его площади.
    split_merged — если True, слипшийся объект main заменяется на >= 2 объекта extra, когда каждый из них
    лежит внутри main >= split_cover своей площади, а суммарно они покрывают >= split_min_coverage площади main.
    """
    def keep_dark(lab):
        n = np.bincount(lab.ravel())
        mean = np.bincount(lab.ravel(), dark.ravel()) / np.maximum(n, 1)
        ok = mean >= min_dark * scale
        ok[0] = False
        return np.where(ok[lab], lab, 0)

    main, extra = keep_dark(main), keep_dark(extra)
    max_a, max_b = int(main.max()), int(extra.max())
    n_b = np.bincount(extra.ravel(), minlength=max_b + 1)
    taken = np.bincount(extra.ravel(), (main > 0).ravel(), minlength=max_b + 1) / np.maximum(n_b, 1)
    add = taken < overlap
    add[0] = False

    if split_merged and max_a > 0 and max_b > 0:
        n_a = np.bincount(main.ravel(), minlength=max_a + 1)
        both = (main > 0) & (extra > 0)
        if both.any():
            stride = max_a + 1
            keys = extra[both].astype(np.int64) * stride + main[both].astype(np.int64)
            uniq, counts = np.unique(keys, return_counts=True)
            b_ids = uniq // stride
            a_ids = uniq % stride
            by_a: dict[int, list[tuple[int, int]]] = {}
            for bid, aid, cnt in zip(b_ids.tolist(), a_ids.tolist(), counts.tolist()):
                if n_b[bid] > 0 and cnt / n_b[bid] >= split_cover:
                    by_a.setdefault(aid, []).append((bid, cnt))
            split_a = np.zeros(max_a + 1, dtype=bool)
            for aid, members in by_a.items():
                if len(members) >= 2 and n_a[aid] > 0:
                    cov = sum(cnt for _, cnt in members) / n_a[aid]
                    if cov >= split_min_coverage:
                        split_a[aid] = True
                        for bid, _ in members:
                            add[bid] = True
            if split_a.any():
                main = np.where(split_a[main], 0, main)

    new = add[extra] & (main == 0)
    top = int(main.max())
    out = np.where(new, extra.astype(np.int32) + top, main.astype(np.int32))
    ids = np.unique(out)
    ids = ids[ids > 0]
    lut = np.zeros(int(out.max()) + 1, np.int32)
    lut[ids] = np.arange(1, len(ids) + 1)
    return lut[out], (ids > top).astype(int)


def _cell_rel_darkness_from_image(
    lab: np.ndarray,
    ids: np.ndarray,
    areas: list[dict],
    image_path,
    tol: float,
) -> np.ndarray | None:
    """Резервный расчёт относительной темноты клеток в контрольных участках для старых cells.npz без dark_mean."""
    from . import wsi

    if not len(ids) or not areas:
        return None
    h, w = lab.shape[:2]
    max_id = int(ids.max())
    cnt = np.zeros(max_id + 1, dtype=np.int64)
    s_dark = np.zeros(max_id + 1, dtype=np.float64)
    pad = max(int(np.ceil(tol)) + 64, 96)
    with wsi.TiledSource(image_path) as src:
        model = wsi.IlluminationModel.from_source(src)
        scale = float(model.dark_scale)
        if scale <= 1e-6:
            return None
        boxes = []
        for a in areas:
            x0 = max(0, int(np.floor(a["x"])) - pad)
            y0 = max(0, int(np.floor(a["y"])) - pad)
            x1 = min(w, int(np.ceil(a["x"] + a["width"])) + pad)
            y1 = min(h, int(np.ceil(a["y"] + a["height"])) + pad)
            if x1 > x0 and y1 > y0:
                boxes.append((y0, y1, x0, x1))
        for y0, y1, x0, x1 in boxes:
            sub_lab = lab[y0:y1, x0:x1]
            if not sub_lab.any():
                continue
            dark_patch = model.darkness_tile(src.read_bgr(y0, y1, x0, x1), y0, y1, x0, x1)
            flat_lab = sub_lab.ravel()
            mask = (flat_lab > 0) & (flat_lab <= max_id)
            if not mask.any():
                continue
            fl = flat_lab[mask]
            fd = dark_patch.ravel()[mask]
            c_box = np.bincount(fl, minlength=max_id + 1)
            d_box = np.bincount(fl, weights=fd, minlength=max_id + 1)
            better = c_box > cnt
            cnt[better] = c_box[better]
            s_dark[better] = d_box[better]
    out = np.zeros(len(ids), dtype=np.float64)
    has = cnt[ids] > 0
    out[has] = (s_dark[ids[has]] / cnt[ids[has]]) / scale
    return out


def calibrate_thresholds(
    lab: np.ndarray,
    control: dict,
    *,
    dark_mean: np.ndarray | None = None,
    dark_scale: float | None = None,
    image_path=None,
    tol: float = 15.0,
    current_min_dark: float = 0.0,
    current_min_area: int = 60,
    um_per_px: float | None = None,
) -> dict:
    """Подбирает пороги (min_dark, min_area) по размеченным контрольным участкам control.json.

    Работает без повторного прогона нейросетей (< 0,3 с), оценивая отсев слабых/мелких ложных
    срабатываний на уже найденных клетках. При current_min_dark/current_min_area базовый балл
    точно совпадает с by_areas() на полном наборе клеток.
    """
    areas = control.get("areas") or []
    marked = control.get("points") or []
    if not areas:
        raise ValueError("нет размеченных контрольных участков")

    xy, area_px, ids = labeled_centers(lab)
    cur_md = float(max(0.0, current_min_dark))
    cur_ma = int(max(1, current_min_area))

    # Берём только клетки в окрестности контрольных участков — на больших панорамах ускоряет перебор на порядок
    if len(xy):
        near = np.zeros(len(xy), dtype=bool)
        for a in areas:
            near |= (
                (xy[:, 0] >= a["x"] - tol)
                & (xy[:, 0] < a["x"] + a["width"] + tol)
                & (xy[:, 1] >= a["y"] - tol)
                & (xy[:, 1] < a["y"] + a["height"] + tol)
            )
        xy = xy[near]
        area_px = area_px[near]
        ids = ids[near]

    base_res = by_areas(xy, marked, areas, tol, labels=lab, ids=ids)
    base_tot = base_res["total"]
    current = {
        "min_dark": round(cur_md, 4),
        "min_area": cur_ma,
        **({"min_area_um2": round(cur_ma * um_per_px * um_per_px, 1)} if um_per_px and um_per_px > 0 else {}),
        **base_tot,
    }

    rel_dark: np.ndarray | None = None
    if dark_mean is not None and dark_scale is not None and float(dark_scale) > 1e-6 and len(ids):
        dm = np.asarray(dark_mean, dtype=np.float64)
        idx = ids - 1
        valid_idx = (idx >= 0) & (idx < len(dm))
        if valid_idx.all():
            rel_dark = dm[idx] / float(dark_scale)
    if rel_dark is None and image_path is not None and len(ids):
        rel_dark = _cell_rel_darkness_from_image(lab, ids, areas, image_path, tol)

    has_darkness = rel_dark is not None
    raw_dark = [cur_md, 0.0, 0.05, 0.1, 0.15, 0.2, 0.25, 0.3, 0.35, 0.4, 0.5, 0.6]
    dark_grid = sorted({round(v, 4) for v in raw_dark if v >= cur_md - 1e-9}) if has_darkness else [round(cur_md, 4)]

    raw_area = [cur_ma, 40, 60, 80, 100, 120, 160, 200, 260, 350, 500, 700]
    area_grid = sorted({int(v) for v in raw_area if v >= cur_ma})

    candidates = []
    for md in dark_grid:
        if has_darkness and md > cur_md + 1e-9:
            mask_d = rel_dark >= md
        else:
            mask_d = np.ones(len(xy), dtype=bool)
        for ma in area_grid:
            if ma > cur_ma:
                mask = mask_d & (area_px >= ma)
            else:
                mask = mask_d
            if md <= cur_md + 1e-9 and ma <= cur_ma:
                tot = base_tot
            else:
                tot = by_areas(xy[mask], marked, areas, tol, labels=lab, ids=ids[mask])["total"]
            cand = {
                "min_dark": md,
                "min_area": ma,
                **({"min_area_um2": round(ma * um_per_px * um_per_px, 1)} if um_per_px and um_per_px > 0 else {}),
                **tot,
            }
            candidates.append(cand)

    # При равном F1 предпочитаем выше recall и ближе к текущим параметрам (не завышаем порог зря)
    def rank_key(c: dict) -> tuple:
        return (
            round(c["f1"], 6),
            round(c["recall"], 6),
            -abs(c["min_dark"] - cur_md),
            -abs(c["min_area"] - cur_ma),
        )

    candidates.sort(key=rank_key, reverse=True)
    best = candidates[0] if candidates else current
    gain_f1 = round(float(best["f1"] - current["f1"]), 4)
    improved = gain_f1 > 1e-4 and (best["min_dark"] != current["min_dark"] or best["min_area"] != current["min_area"])
    if not improved:
        best = current
        gain_f1 = 0.0

    # Короткий диагностический совет, если преобладают пропуски (пороги отсева их не вернут)
    advice = ""
    if not improved and base_tot["fn"] > base_tot["fp"] and base_tot["fn"] >= 3:
        advice = "misses"

    return {
        "current": current,
        "best": best,
        "gain_f1": gain_f1,
        "improved": improved,
        "has_darkness": has_darkness,
        "advice": advice,
        "areas_count": len(areas),
        "points_count": int(base_tot["n"]),
        "candidates": candidates[:5],
    }
