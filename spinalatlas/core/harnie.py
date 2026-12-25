"""Независимое животное: сечения 3D-модели серого вещества кошки (Harnie et al., 2026, CC BY 4.0).

Модель изогнута, поэтому сечения строятся перпендикулярно местной оси мозга.
"""
from __future__ import annotations

import json

import numpy as np
from scipy.ndimage import gaussian_filter1d
from shapely.geometry import Polygon

from .paths import resolve


def _solid(path):
    from OCP.STEPControl import STEPControl_Reader
    r = STEPControl_Reader()
    r.ReadFile(str(resolve(path)))
    r.TransferRoots()
    return r.OneShape()


def _section(solid, p, n, step=0.03) -> np.ndarray | None:
    """Самый длинный контур сечения плоскостью: точки в пространстве."""
    loops = _loops(solid, p, n, step)
    return max(loops, key=len) if loops else None


def _loops(solid, p, n, step) -> list[np.ndarray]:
    from OCP.BRepAdaptor import BRepAdaptor_Curve
    from OCP.BRepAlgoAPI import BRepAlgoAPI_Section
    from OCP.GCPnts import GCPnts_UniformAbscissa
    from OCP.gp import gp_Dir, gp_Pln, gp_Pnt
    from OCP.TopAbs import TopAbs_EDGE
    from OCP.TopExp import TopExp_Explorer
    from OCP.TopoDS import TopoDS
    e = TopExp_Explorer(BRepAlgoAPI_Section(solid, gp_Pln(gp_Pnt(*map(float, p)), gp_Dir(*map(float, n))), True).Shape(), TopAbs_EDGE)
    parts = []
    while e.More():
        c = BRepAdaptor_Curve(TopoDS.Edge(e.Current()))
        u = GCPnts_UniformAbscissa(c, step)
        if u.IsDone() and u.NbPoints() > 1:
            q = [c.Value(u.Parameter(i + 1)) for i in range(u.NbPoints())] + [c.Value(c.LastParameter())]
            parts.append(np.array([(v.X(), v.Y(), v.Z()) for v in q]))
        e.Next()
    loops = []
    while parts:
        out = parts.pop(int(np.argmax([len(q) for q in parts])))
        while parts:  # сшивка рёбер по ближайшим концам
            d = [min(np.linalg.norm(q[0] - out[-1]), np.linalg.norm(q[-1] - out[-1])) for q in parts]
            i = int(np.argmin(d))
            if d[i] > 0.1:
                break
            q = parts.pop(i)
            out = np.vstack([out, q if np.linalg.norm(q[0] - out[-1]) <= np.linalg.norm(q[-1] - out[-1]) else q[::-1]])
        loops.append(out)
    return loops


def _centroid(q: np.ndarray, o, u, v) -> np.ndarray:
    p = Polygon(np.c_[(q - o) @ u, (q - o) @ v]).buffer(0).centroid
    return o + p.x * u + p.y * v


def slices(step_file, spacing: float = 1.0) -> list[dict]:
    """Сечения через равные расстояния вдоль z. Координаты в плоскости: u — вправо, v — к +y."""
    solid = _solid(step_file)
    from OCP.Bnd import Bnd_Box
    from OCP.BRepBndLib import BRepBndLib
    b = Bnd_Box()
    BRepBndLib.Add_s(solid, b)
    zs = np.arange(b.CornerMin().Z() + 1.5, b.CornerMax().Z() - 1.5, spacing)
    ex, ey, ez = np.eye(3)
    c = []
    for z in zs:
        q = _section(solid, (0, 0, z), ez, 0.1)
        c.append(_centroid(q, np.array([0, 0, z]), ex, ey) if q is not None else np.full(3, np.nan))
    c = np.array(c)
    ok = ~np.isnan(c[:, 0])
    c = np.c_[[np.interp(zs, zs[ok], c[ok, k]) for k in range(3)]].T
    axis = np.gradient(np.c_[[gaussian_filter1d(c[:, k], 5 / spacing) for k in range(3)]].T, axis=0)
    axis /= np.linalg.norm(axis, axis=1, keepdims=True)
    out = []
    for p, n in zip(c, axis):
        q = _section(solid, p, n)
        if q is None or np.linalg.norm(q[0] - q[-1]) > 0.2:
            continue
        u = np.cross(ey, n)
        u /= np.linalg.norm(u)
        v = np.cross(n, u)
        g = Polygon(np.c_[(q - p) @ u, (q - p) @ v]).buffer(0)
        g = max(getattr(g, "geoms", [g]), key=lambda k: k.area)
        out.append({"center": p.round(4).tolist(), "axis": n.round(5).tolist(), "contour": np.array(g.exterior.coords).round(4).tolist()})
    return out


def cached(step_file, cache) -> list[dict]:
    p = resolve(cache)
    if not p.exists():
        p.write_text(json.dumps(slices(step_file)), encoding="utf-8")
    sl = json.loads(p.read_text(encoding="utf-8"))
    if "turn" not in sl[0]:
        for s in sl:
            g, sym, a = upright(np.array(s["contour"]))
            s |= {"turn": a, "symmetry": sym, "upright": np.array(g.exterior.coords).round(4).tolist()}
        p.write_text(json.dumps(sl), encoding="utf-8")
    return sl


def cord_areas(step_file, cache, sl: list[dict], every: int) -> dict[int, float]:
    """Площадь всего среза (внешний контур белого вещества) в плоскостях сечений серого, мм²."""
    p = resolve(cache)
    if not p.exists():
        solid, out = _solid(step_file), {}
        for i in range(0, len(sl), every):
            c, n = np.array(sl[i]["center"]), np.array(sl[i]["axis"])
            u = np.cross([0, 1.0, 0], n)
            u /= np.linalg.norm(u)
            v = np.cross(n, u)
            a = [Polygon(np.c_[(q - c) @ u, (q - c) @ v]).buffer(0).area for q in _loops(solid, c, n, 0.1) if len(q) > 3 and np.linalg.norm(q[0] - q[-1]) < 0.2]
            if a:
                out[i] = round(float(max(a)), 4)
        p.write_text(json.dumps(out), encoding="utf-8")
    return {int(k): v for k, v in json.loads(p.read_text(encoding="utf-8")).items()}


def upright(contour: np.ndarray, px: float = 40.0) -> tuple[Polygon, float, float]:
    return upright_full(contour, px)[:3]


def upright_full(contour: np.ndarray, px: float = 40.0) -> tuple[Polygon, float, float, float, float]:
    """Поворачивает сечение осью симметрии вертикально; начало — середина спайки на оси. Возвращает симметрию и угол."""
    import cv2
    c = np.asarray(contour)
    r = np.abs(c).max() * 1.5
    n = int(2 * r * px) | 1
    best = (-1.0, 0.0, 0.0)
    for step, span, around in ((4.0, 40.0, 0.0), (1.0, 4.0, None)):
        for a in np.arange(-span, span + 0.1, step) + (best[1] if around is None else around):
            t = np.radians(a)
            q = c @ np.array([[np.cos(t), np.sin(t)], [-np.sin(t), np.cos(t)]])
            m = np.zeros((n, n), np.uint8)
            cv2.fillPoly(m, [np.round(q * px + n // 2).astype(np.int32)], 1)
            cols = m.sum(0).astype(float)
            f, b = (np.fft.rfft(q, 2 * n, axis=1) for q in (m, m[:, ::-1]))
            g = np.fft.irfft((f * np.conj(b)).sum(0), 2 * n)  # сдвиг только вдоль x
            k = int(np.argmax(g))
            i = g[k]
            k = k - 2 * n if k > n else k
            best = max(best, (float(i / (2 * cols.sum() - i)), float(a), k / 2 / px))
    sym, a, dx = best
    t = np.radians(a)
    p = Polygon(c @ np.array([[np.cos(t), np.sin(t)], [-np.sin(t), np.cos(t)]]) - [dx, 0]).buffer(0)
    y0, y1 = p.bounds[1], p.bounds[3]
    from shapely.geometry import LineString
    line = p.intersection(LineString([(0, y0 - 1), (0, y1 + 1)]))
    y = line.centroid.y if not line.is_empty else p.centroid.y
    from shapely.affinity import translate
    return translate(p, 0, -y), sym, a, dx, y


def halves(p: Polygon) -> dict[str, Polygon]:
    """Левая и правая половины; x — от срединной линии."""
    from shapely.affinity import scale
    from shapely.geometry import box
    big = lambda g: max(getattr(g, "geoms", [g]), key=lambda q: q.area)
    return {"left": big(scale(p, -1, 1, origin=(0, 0)).intersection(box(0, -99, 99, 99))), "right": big(p.intersection(box(0, -99, 99, 99)))}


def stl_vertices(path, keep: int = 60000) -> np.ndarray:
    t = np.fromfile(path, np.dtype([("n", "<f4", 3), ("v", "<f4", (3, 3)), ("a", "<u2")]), offset=84)
    v = t["v"][:, 0].astype(float)
    return v[:: max(1, len(v) // keep)]


def attachments(folder, sl: list[dict]) -> dict[str, dict]:
    """Где корешки каждого сегмента касаются мозга: номера сечений и сторона (дорсальная, вентральная)."""
    from scipy.spatial import cKDTree
    c, ax = np.array([s["center"] for s in sl]), np.array([s["axis"] for s in sl])
    turn = np.radians([s["turn"] for s in sl])
    turn = gaussian_filter1d(turn, 4)
    pts = {}
    for f in sorted(resolve(folder).glob("*_rootlets.stl")):
        v = stl_vertices(f)
        i = cKDTree(c).query(v)[1]
        for _ in range(3):  # ближайшее сечение вдоль оси
            i = np.clip(np.round(i + ((v - c[i]) * ax[i]).sum(1)).astype(int), 0, len(c) - 1)
        d = v - c[i]
        keep = np.abs((d * ax[i]).sum(1)) < 1.5  # корешки за концом модели
        i, d = i[keep], d[keep]
        d -= (d * ax[i]).sum(1, keepdims=True) * ax[i]
        u = np.cross([0, 1.0, 0], ax[i])
        u /= np.linalg.norm(u, axis=1, keepdims=True)
        w = np.cross(ax[i], u)
        x, y = (d * u).sum(1), (d * w).sum(1)
        t = turn[i]
        x, y = x * np.cos(t) - y * np.sin(t), x * np.sin(t) + y * np.cos(t)
        pts[f.stem.replace("_rootlets", "")] = (i, np.hypot(x, y), y > 0)
    out = {}
    for dorsal in (True, False):
        near = np.full(len(c), np.inf)  # поверхность мозга: ближайшие к оси корешки
        for i, r, d in pts.values():
            np.minimum.at(near, i[d == dorsal], r[d == dorsal])
        ok = np.isfinite(near)
        near = np.interp(np.arange(len(c)), np.where(ok)[0], near[ok])
        near = gaussian_filter1d(near, 3)
        for k, (i, r, d) in pts.items():
            m = (d == dorsal) & (r < near[i] + 0.25)
            if m.sum() > 20:
                out.setdefault(k, {})["dorsal" if dorsal else "ventral"] = [float(q) for q in np.percentile(i[m], [2, 50, 98])]
    return out


def segments(att: dict[str, dict], n: int) -> tuple[list[str], dict[str, float]]:
    """Сегмент каждого сечения. Как в атласе: промежуток перед корешками и сами корешки, то есть граница —
    каудальный край корешков. Номера сечений растут рострально, поэтому каудальный край — меньший номер."""
    from .atlas import SEGMENTS
    names = [s for s in SEGMENTS if f"{s}_left" in att or f"{s}_right" in att]
    end = {s: float(np.median([v[0] for side in ("left", "right") for v in att.get(f"{s}_{side}", {}).values()])) for s in names}
    lab = [""] * n
    for i in range(n):
        for s in names:  # от ростральных к каудальным
            if i >= end[s]:
                lab[i] = s
                break
    return lab, end


GROUPS = {"шейное утолщение C5-T1": ("C5", "C6", "C7", "C8", "T1"), "верхние шейные C3-C4": ("C3", "C4"),
          "грудной T2-T13": tuple(f"T{i}" for i in range(2, 14)), "верхние поясничные L1-L3": ("L1", "L2", "L3"),
          "поясничное утолщение L4-S1": ("L4", "L5", "L6", "L7", "S1")}


def queries(cfg: dict) -> tuple[list[dict], np.ndarray, list[int]]:
    """Половины серого вещества каждого взятого сечения, номер его сегмента и номер сечения."""
    from . import atlas, level
    sl = cached(cfg["step"], cfg["cache"])
    lab, _ = segments(attachments(cfg["rootlets"], sl), len(sl))
    use = [i for i in range(0, len(sl), cfg["every"]) if lab[i] and sl[i]["symmetry"] >= cfg["min_symmetry"]]
    qs = [{k: level.from_polygon(h) for k, h in halves(Polygon(sl[i]["upright"])).items()} for i in use]
    return qs, np.array([atlas.SEGMENTS.index(lab[i]) for i in use]), use


def evaluate(cfg: dict, run) -> dict:
    from . import atlas, io, level
    measure = cfg.get("measure", "iou_shape")
    sl = cached(cfg["step"], cfg["cache"])
    att = attachments(cfg["rootlets"], sl)
    lab, end = segments(att, len(sl))
    spread = [np.ptp([v[0] for side in ("left", "right") for v in att.get(f"{s}_{side}", {}).values()]) for s in end]
    at = atlas.load()
    ref = {k: level.from_atlas(v) for k, v in at.items()}
    ids, feats = list(ref), list(ref.values())
    idx = np.array([atlas.SEGMENTS.index(i.split("_")[0]) for i in ids])
    qs, truth, use = queries(cfg)
    out = {"slices": len(sl), "used": len(use), "segments_found": len(end), "border_spread_median_slices": float(np.median(spread)), "border_spread_max_slices": float(max(spread))}
    rows = {}
    area = cord_areas(cfg["white_step"], cfg["white_cache"], sl, cfg["every"])
    frac = np.array([Polygon(sl[i]["upright"]).area / area[i] for i in use])
    out["fraction_range"] = f"{frac.min():.2f}-{frac.max():.2f}"
    t = level.load_calibration(measure)["temperature"]
    shape = np.array([np.mean([level.probabilities(level.scores(h, feats, (measure,)), t) for h in q.values()], 0) for q in qs])
    prior = level.fraction_likelihood(frac, np.array([f["fraction"] for f in feats]), cfg["fraction_log_sd"])
    both = shape * prior
    both /= both.sum(1, keepdims=True)
    only = prior / prior.sum(1, keepdims=True)
    # номера сечений растут рострально, позиции атласа — каудально
    path = lambda q: level.monotone_path(q[::-1])[::-1]
    for name, ps, order in (("форма", shape, False), ("доля", only, False), ("форма+доля", both, False), ("форма+порядок", shape, True), ("форма+доля+порядок", both, True)):
        seg = np.stack([ps[:, idx == k].sum(1) for k in range(len(atlas.SEGMENTS))], 1)
        best = idx[path(ps)] if order else seg.argmax(1)
        err = best - truth
        near = lambda c: np.array([seg[j, max(0, k - 1):k + 2].sum() for j, k in enumerate(c)])
        for g, names in GROUPS.items():
            m = np.isin([atlas.SEGMENTS[k] for k in truth], names)
            out[f"{name} | {g} | верно; ±1; ±2"] = f"{(err[m] == 0).mean():.2f}; {(abs(err[m]) <= 1).mean():.2f}; {(abs(err[m]) <= 2).mean():.2f} (n={m.sum()})"
        enl = np.isin([atlas.SEGMENTS[k] for k in truth], GROUPS["шейное утолщение C5-T1"] + GROUPS["поясничное утолщение L4-S1"])
        claimed = near(best)
        out |= {f"{name}_enlargements_within1": float((abs(err[enl]) <= 1).mean()), f"{name}_all_within1": float((abs(err) <= 1).mean()),
                f"{name}_claimed_within1": float(claimed.mean()), f"{name}_median_abs_error": float(np.median(abs(err)))}
        hi = claimed >= 0.8
        if hi.any():
            out[f"{name}_when_claimed_80"] = f"{(abs(err[hi]) <= 1).mean():.2f} (n={hi.sum()})"
        rows[name] = [{"slice": i, "z": sl[i]["center"][2], "true": lab[i], "best": atlas.SEGMENTS[b], "fraction": float(frac[j]), "p_true": float(seg[j, truth[j]]), "claimed_within1": float(claimed[j])}
                      for j, (i, b) in enumerate(zip(use, best))]
    io.write_json(run / "slices.json", {"caudal_borders": end, **rows})
    for s in end:
        m = [r["best"] for r in rows["форма+доля"] if r["true"] == s]
        out[f"ответы для {s}"] = " ".join(f"{k}×{m.count(k)}" for k in sorted(set(m), key=lambda k: (-m.count(k), atlas.SEGMENTS.index(k)))) or "—"
    return out
