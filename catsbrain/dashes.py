"""Автоматическая сборка пунктирных границ схемы атласа в линии.

Штрихи — короткие тонкие пятна; буквы крупнее, выноски длиннее, контур — большая связная линия.
Соседние штрихи соединяются, если один продолжает другой. Подписи областей не распознаются.
"""
from __future__ import annotations

import cv2
import numpy as np
from shapely.geometry import LineString, Point

from . import lamina


def find(page: np.ndarray, gray_px) -> list[dict]:
    """Штрихи внутри серого вещества: концы (x, y), направление и длина."""
    # Увеличение даёт устойчивую форму штрихам толщиной 1-2 px
    x0, y0, x1, y1 = (int(v) for v in gray_px.bounds)
    x0, y0, x1, y1 = x0 - 5, y0 - 5, x1 + 6, y1 + 6
    k = 3
    a = cv2.resize(page[y0:y1, x0:x1], None, fx=k, fy=k, interpolation=cv2.INTER_CUBIC)
    n, lab, st, _ = cv2.connectedComponentsWithStats((a < 150).astype(np.uint8), connectivity=8)
    out = []
    for i in range(1, n):
        w, h, area = st[i, 2], st[i, 3], st[i, 4]
        if area < 30 or max(w, h) > 14.5 * k:
            continue
        ys, xs = np.nonzero(lab[st[i, 1]:st[i, 1] + h, st[i, 0]:st[i, 0] + w] == i)
        p = np.c_[xs + st[i, 0], ys + st[i, 1]].astype(float)
        c = p.mean(0)
        _, s, v = np.linalg.svd(p - c, full_matrices=False)
        t = (p - c) @ v[0]
        q = (p - c) @ v[1]
        length, width = np.ptp(t) / k, np.ptp(q) / k
        if length < 3 or length > 14 or width > 5.2 or width > 0.85 * length:
            continue
        m = (c + 0.5) / k - 0.5 + [x0, y0]
        out.append({"a": m + v[0] * t.min() / k, "b": m + v[0] * t.max() / k, "c": m, "length": length})
    return [d for d in out if gray_px.buffer(2).contains(Point(d["c"]))]


def _link(pieces: list[list], max_gap: float, max_turn: float) -> list[list]:
    """Соединяет концы ломаных: взаимно лучшие пары с малым разрывом и поворотом."""
    while True:
        ends = []
        for i, p in enumerate(pieces):
            for e in (0, -1):
                q = np.array(p if e == 0 else p[::-1])
                j = min(len(q) - 1, 3)
                d = q[0] - q[j]
                ends.append((i, e, q[0], d / (np.linalg.norm(d) + 1e-9)))
        n = len(ends)
        if n < 2:
            return pieces
        cost = np.full((n, n), np.inf)
        for u in range(n):
            for v in range(u + 1, n):
                if ends[u][0] == ends[v][0] and len(pieces[ends[u][0]]) < 7:
                    continue
                g = ends[v][2] - ends[u][2]
                dist = np.linalg.norm(g)
                if dist > max_gap:
                    continue
                turn = np.degrees(np.arccos(np.clip(-ends[u][3] @ ends[v][3], -1, 1)))
                side = 0.0
                if dist > 2:
                    side = max(np.degrees(np.arccos(np.clip(ends[u][3] @ g / dist, -1, 1))), np.degrees(np.arccos(np.clip(-ends[v][3] @ g / dist, -1, 1))))
                if turn > max_turn or side > max_turn:
                    continue
                cost[u, v] = cost[v, u] = dist + 0.12 * (turn + side)
        best = cost.argmin(1)
        pairs = [(cost[u, best[u]], u, best[u]) for u in range(n) if u < best[u] and best[best[u]] == u and np.isfinite(cost[u, best[u]])]
        if not pairs:
            return pieces
        used, new = set(), []
        for _, u, v in sorted(pairs):
            i, j = ends[u][0], ends[v][0]
            if i in used or j in used:
                continue
            used |= {i, j}
            if i == j:
                new.append([*pieces[i], pieces[i][0]])
            else:
                left = pieces[i] if ends[u][1] == -1 else pieces[i][::-1]
                right = pieces[j] if ends[v][1] == 0 else pieces[j][::-1]
                new.append([*left, *right])
        closed = [p for p in new if np.allclose(p[0], p[-1])]
        rest = [p for p in new if not np.allclose(p[0], p[-1])] + [p for i, p in enumerate(pieces) if i not in used]
        if closed:
            return _link(rest, max_gap, max_turn) + closed if rest else closed
        pieces = rest


def lines(page: np.ndarray, pos: dict) -> list[np.ndarray]:
    """Границы в мм. Свободные концы продолжаются до контура или другой линии."""
    from shapely.geometry import Polygon
    gray = Polygon(lamina.to_px(pos["gray_matter"].exterior.coords, pos)[:, ::-1])
    pieces = [[tuple(d["a"]), tuple(d["b"])] for d in find(page, gray)]
    open_, closed = pieces, []
    for gap, turn in ((8, 40), (11, 55), (17, 30), (30, 22)):
        got = _link(open_, gap, turn)
        closed += [p for p in got if np.allclose(p[0], p[-1])]
        open_ = [p for p in got if not np.allclose(p[0], p[-1])]
    ring = []  # почти замкнутые кольца ядер, прерванные буквой, выноской или контуром
    for p in open_:
        line = LineString(p)
        if len(p) >= 8 and np.linalg.norm(np.subtract(p[0], p[-1])) < min(0.35 * line.length, 40):
            ring.append(p)
    closed += [[*p, p[0]] for p in ring]
    open_ = [p for p in open_ if p not in ring]
    keep = [p for p in open_ if len(p) >= 6 or (len(p) >= 4 and LineString(p).length > 18)]
    out = [np.array(p) for p in closed if LineString(p).length > 25]
    edge = gray.exterior
    done = []
    for i, p in enumerate(keep):
        q = [np.array(v) for v in p]
        others = [LineString(o) for j, o in enumerate(keep) if j != i] + [LineString(o) for o in out]
        for end in (0, -1):
            tip, back = q[end], q[min(3, len(q) - 1)] if end == 0 else q[-min(4, len(q))]
            d = (tip - back) / (np.linalg.norm(tip - back) + 1e-9)
            ray = LineString([tip, tip + d * 18])
            hits = [Point(tip).distance(g) for t in [edge, *others] if not (g := ray.intersection(t)).is_empty]
            if hits:
                new = tip + d * (min(hits) + 0.5)
            else:
                near = min([edge, *others], key=lambda t: t.distance(Point(tip)))
                if near.distance(Point(tip)) > 14:
                    continue
                g = near.interpolate(near.project(Point(tip)))
                new = np.array([g.x, g.y])
            q.insert(0 if end == 0 else len(q), new)
        done.append(np.array(q))
    return [lamina.to_mm(p[:, ::-1], pos) for p in [*done, *out]]


def oval(ring, marks: list[dict], order: int = 2) -> np.ndarray | None:
    """Гладкий контур ядра по штрихам вокруг грубого кольца (x, y). None, если штрихов мало: тогда остаётся грубое кольцо.

    Буквы и выноски внутри ядра не мешают: учитываются только штрихи, идущие вдоль кольца.
    """
    from shapely.geometry import Polygon
    poly = Polygon(ring).buffer(0)
    if poly.is_empty or poly.geom_type != "Polygon":
        return None
    c = np.array(poly.centroid.coords[0])
    far = 4 * np.sqrt(poly.area) + 10

    def radius(t):
        g = LineString([c, c + far * np.array([np.cos(t), np.sin(t)])]).intersection(poly.exterior)
        return Point(c).distance(g) if not g.is_empty else np.nan
    if not poly.contains(Point(c)):
        return None
    pts = []
    for k, d in enumerate(marks):
        r = np.linalg.norm(d["c"] - c)
        t = np.arctan2(*(d["c"] - c)[::-1])
        r0 = radius(t)
        if not abs(r - r0) < max(0.25 * r0, 3):
            continue
        e = 0.15
        q0, q1 = (c + radius(t + s) * np.array([np.cos(t + s), np.sin(t + s)]) for s in (-e, e))
        u, v = q1 - q0, d["b"] - d["a"]
        if abs(u @ v) < 0.75 * np.linalg.norm(u) * np.linalg.norm(v):
            continue
        for p in (d["a"], d["c"], d["b"]):
            t = np.arctan2(*(p - c)[::-1])
            pts.append((k, t, np.log(np.linalg.norm(p - c) / radius(t))))
    pts = np.array(pts)
    base = lambda t: np.column_stack([np.ones_like(t)] + [f(n * t) for n in range(1, order + 1) for f in (np.cos, np.sin)])
    reg = np.diag([0.0] + [0.3 * n * n for n in range(1, order + 1) for _ in range(2)])
    for _ in range(4):
        if len(pts) < 15:
            return None
        s = np.sort(pts[:, 1])
        if np.diff(np.r_[s, s[0] + 2 * np.pi]).max() > np.radians(110):
            return None
        X = base(pts[:, 1])
        w = np.linalg.solve(X.T @ X + reg, X.T @ pts[:, 2])
        res = np.abs(X @ w - pts[:, 2])
        ok = res < max(0.06, 2.5 * np.median(res))
        if ok.all():
            break
        pts = pts[ok]
    t = np.linspace(0, 2 * np.pi, 49)[:-1]
    r = np.array([radius(a) for a in t]) * np.exp(base(t) @ w)
    q = c + r[:, None] * np.c_[np.cos(t), np.sin(t)]
    return np.vstack([q, q[:1]])


def along_outline(page: np.ndarray, pos: dict, region, reach: float = 7.0) -> list[tuple[np.ndarray, np.ndarray]]:
    """Пунктир, прижатый к контуру там, где область region касается края: линии и точки внутри узкой полосы, мм."""
    import shapely
    from scipy.ndimage import map_coordinates, uniform_filter1d
    from shapely.geometry import Polygon
    from shapely.ops import linemerge
    gray = Polygon(lamina.to_px(pos["gray_matter"].exterior.coords, pos)[:, ::-1])
    reg = Polygon(lamina.to_px(region.exterior.coords, pos)[:, ::-1])
    g = gray.exterior.intersection(reg.buffer(0.7))
    g = g.difference(LineString([(pos["mid_px"], 0), (pos["mid_px"], page.shape[0])]).buffer(3))  # срединная линия — не край
    g = linemerge([k for k in g.geoms if k.length > 0]) if g.geom_type == "MultiLineString" else g
    inner = reg.exterior.difference(gray.exterior.buffer(1.5))
    out = []
    for part in getattr(g, "geoms", [g]):
        if part.geom_type != "LineString" or part.length < 14:
            continue
        s = np.arange(0, part.length, 1.0)
        p = np.array([part.interpolate(v).coords[0] for v in s])
        wide = np.array([[part.interpolate(max(v - 4, 0)).coords[0], part.interpolate(min(v + 4, part.length)).coords[0]] for v in s])
        t = wide[:, 1] - wide[:, 0]
        n = np.c_[-t[:, 1], t[:, 0]] / (np.linalg.norm(t, axis=1)[:, None] + 1e-9)
        if np.mean([gray.contains(Point(a + 3 * b)) for a, b in zip(p, n)]) < 0.5:
            n = -n
        off = np.arange(0, reach + 0.1, 0.5)
        q = p[:, None] + off[None, :, None] * n[:, None]
        # Линейная интерполяция: кубическая рядом с чёрным контуром даёт ложный гребень
        dark = np.maximum(226 - map_coordinates(page.astype(np.float32), [q[..., 1], q[..., 0]], order=1, mode="nearest"), 0)
        # Сам контур — тёмная полоса от края. Штрих отделён от него просветом около 1 px, поэтому ищется гребень:
        # насколько темнее стало после самого светлого места между краем и точкой
        gain = np.clip((dark - np.minimum.accumulate(np.where(off < 1, 999, dark), axis=1)) / 35, 0, 1) - 0.03 * off
        gain[:, off < 1.5] = -0.3
        if not inner.is_empty:  # граница II/III рядом: на неё переходить нельзя
            gain[shapely.distance(shapely.points(q), inner) < 1.8] = -0.3
        cost, back = -gain[0].copy(), np.zeros(gain.shape, int)
        step = 1.2 * np.abs(off[:, None] - off[None])
        for i in range(1, len(s)):  # гладкий путь с наибольшей суммарной темнотой
            m = cost[None] + step
            back[i] = m.argmin(1)
            cost = m.min(1) - gain[i]
        path = np.zeros(len(s), int)
        path[-1] = cost.argmin()
        for i in range(len(s) - 1, 0, -1):
            path[i - 1] = back[i, path[i]]
        hit = (gain[np.arange(len(s)), path] > 0.25).astype(float)
        dens = uniform_filter1d(hit, 19, mode="nearest")
        run = np.flatnonzero(dens >= 0.35)
        for r in np.split(run, np.flatnonzero(np.diff(run) > 1) + 1):
            r = r[slice(*(np.flatnonzero(hit[r])[[0, -1]] + [0, 1]))] if hit[r].any() else r[:0]  # от первого до последнего штриха
            if len(r) < 12:
                continue
            line = np.array([q[i, path[i]] for i in r[::2]])
            a, b = p[max(r[0] - 2, 0)] - 1.5 * n[r[0]], p[min(r[-1] + 2, len(p) - 1)] - 1.5 * n[r[-1]]
            mid = r[len(r) // 2]
            out.append((lamina.to_mm(np.vstack([a, line, b])[:, ::-1], pos), lamina.to_mm(((p[mid] + q[mid, path[mid]]) / 2)[None, ::-1], pos)[0]))
    return out
