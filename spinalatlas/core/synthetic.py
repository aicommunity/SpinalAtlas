"""Синтетические срезы: рисунок по атласу с известным уровнем, деформацией, пластинами и нейронами.

Нужны для курса и проверок: настоящие снимки публиковать нельзя, а здесь ответ известен точно.
Это не замена гистологии: окраска, артефакты и разнообразие формы сильно упрощены.
"""
from __future__ import annotations

import cv2
import numpy as np
from shapely import contains_xy
from shapely.affinity import scale as mirror
from shapely.geometry import Polygon, mapping, shape
from shapely.ops import unary_union

from . import atlas, regions

# Нейронов на мм² и радиус тела в мкм. Порядок величин для рисунка, не измерения
CELLS = {"I": (260, 5), "II": (900, 4), "III": (520, 5), "IV": (300, 7), "V": (190, 9), "VI": (210, 8), "VII": (120, 10), "VIII": (110, 12), "IX": (85, 21),
         "X": (240, 6), "CN": (75, 17), "IML": (240, 10), "IMM": (240, 9), "CCN": (120, 13), "SPN": (210, 10), "ON": (170, 14)}


def _warp(rng, w: float, h: float, strength: float):
    """Плавная деформация: немного растяжения и три волны. Срединная линия остаётся прямой."""
    sx, sy = 1 + rng.normal(0, 2 * strength, 2)
    waves = [(rng.uniform(0.5, 1.6) * np.pi / w, rng.uniform(0.5, 1.6) * np.pi / h, *rng.uniform(0, 2 * np.pi, 2), *(rng.normal(0, strength, 2) * [w, h])) for _ in range(3)]

    def f(xy):
        p = np.asarray(xy, float)
        x, y = p[:, 0], p[:, 1]
        dx = sum(a * np.sin(kx * x + ph) * np.cos(ky * y) for kx, ky, ph, _, a, _ in waves)
        dy = sum(b * np.sin(ky * y + ph) * np.cos(kx * x) for kx, ky, _, ph, _, b in waves)
        near = np.clip(x / (0.25 * w), 0, 1)
        return np.c_[np.maximum(x * sx + dx * near, 0), y * sy + dy]
    return f


def _map(poly, f):
    q = poly.segmentize(0.03)
    return Polygon(f(np.array(q.exterior.coords)), [f(np.array(r.coords)) for r in q.interiors]).buffer(0)


def section(position: str = "L4_M", stain: str = "myelin", seed: int = 0, um_per_px: float = 4.0, strength: float = 0.02) -> tuple[np.ndarray, dict]:
    """Снимок BGR и ответ: уровень, контуры, области и нейроны в пикселях снимка."""
    at = atlas.load()
    if position not in at or at[position].get("cord") is None:
        raise ValueError(f"нет контура среза для позиции {position}")
    if stain not in ("myelin", "neun"):
        raise ValueError("окраска: myelin или neun")
    rng = np.random.default_rng(seed)
    pos, regs = at[position], regions.load(position)
    cord, gm = pos["cord"], pos["gray_matter"]
    x0, y0, x1, y1 = cord.bounds
    f = _warp(rng, x1, y1 - y0, strength)
    k, pad = 1000 / um_per_px, 0.35
    mid, top = x1 * (1 + 4 * strength) + pad, y1 * (1 + 4 * strength) + pad
    w, h = round(2 * mid * k), round((top - y0 * (1 + 4 * strength) + pad) * k)

    def px(poly, side):
        p = mirror(poly, side, 1, origin=(0, 0))
        p = max(getattr(p, "geoms", [p]), key=lambda g: g.area)
        return Polygon((np.array(p.exterior.coords) * [1, -1] + [mid, top]) * k, [(np.array(r.coords) * [1, -1] + [mid, top]) * k for r in p.interiors])

    half_cord, half_gm = _map(cord, f), _map(gm, f)
    warped = [{"name": r["name"], "polygon": _map(r["polygon"], f)} for r in regs]
    sides = {"left": -1, "right": 1}
    cords = unary_union([px(half_cord.buffer(0.004), s) for s in sides.values()])
    grays = unary_union([px(half_gm.buffer(0.004), s) for s in sides.values()])
    canal = np.array([mid, top]) * k

    def fill(img, poly, value):
        for g in getattr(poly, "geoms", [poly]):
            cv2.fillPoly(img, [np.round(np.array(g.exterior.coords)).astype(np.int32)], value, cv2.LINE_AA)

    noise = lambda sigma, amp: amp * (lambda n: n / (n.std() + 1e-9))(cv2.GaussianBlur(rng.normal(0, 1, (h, w)).astype(np.float32), (0, 0), sigma))
    img = np.full((h, w, 3), (246, 247, 248), np.uint8)
    neurons = []
    if stain == "myelin":
        fill(img, cords, (74, 84, 96))
        fill(img, grays, (150, 196, 222))
        body = np.zeros((h, w), np.uint8)
        fill(body, cords, 255)
        tex = noise(1.2, 9) + noise(9, 5)
        img = np.where(body[..., None] > 0, np.clip(img.astype(np.float32) + tex[..., None], 0, 255), img).astype(np.uint8)
    else:
        fill(img, cords, (226, 228, 230))
        fill(img, grays, (214, 219, 224))
        for side, s in sides.items():
            for r in warped:
                per_mm2, radius = CELLS.get(r["name"], (120, 8))
                n = rng.poisson(per_mm2 * r["polygon"].area)
                a, b, c, d = r["polygon"].bounds
                pts = rng.uniform((a, b), (c, d), (max(20 * n, 60), 2))
                pts = pts[contains_xy(r["polygon"].buffer(-radius / 1000), pts[:, 0], pts[:, 1])][:n]
                for p in pts:
                    neurons.append({"x": round(float((s * p[0] + mid) * k), 2), "y": round(float((top - p[1]) * k), 2), "region": r["name"], "side": side,
                                    "r_um": round(float(radius * rng.lognormal(0, 0.18)), 2)})
        for q in neurons:
            r = q["r_um"] / um_per_px
            ax = (max(1.2, r * rng.uniform(0.9, 1.3)), max(1.0, r * rng.uniform(0.65, 0.95)))
            v = rng.uniform(55, 105)
            cv2.ellipse(img, (round(q["x"] * 16), round(q["y"] * 16)), (round(ax[0] * 16), round(ax[1] * 16)), float(rng.uniform(0, 180)), 0, 360, (v * 1.05, v * 0.9, v), -1, cv2.LINE_AA, 4)
        img = np.clip(img.astype(np.float32) + (noise(0.8, 3) + noise(20, 3))[..., None], 0, 255).astype(np.uint8)
    r = max(3, round(0.045 * k))
    cv2.ellipse(img, tuple(int(round(v)) for v in canal), (r, round(1.3 * r)), 0, 0, 360, (246, 247, 248), -1, cv2.LINE_AA)
    img = cv2.GaussianBlur(img, (0, 0), 0.7)
    feats = [{"type": "Feature", "geometry": mapping(px(r["polygon"], s)), "properties": {"name": r["name"], "side": side}} for side, s in sides.items() for r in warped if not r["polygon"].is_empty and r["polygon"].geom_type == "Polygon"]
    truth = {"synthetic": True, "position": position, "segment": position.split("_")[0], "stain": stain, "seed": seed, "um_per_px": um_per_px, "canal_px": canal.round(2).tolist(),
             "gray_matter": mapping(grays), "cord": mapping(cords), "regions": {"type": "FeatureCollection", "features": feats}, "neurons": neurons}
    return img, truth


TROUBLES = ("glass", "shade", "pale", "vessel", "roots", "fold", "debris", "stitch")


def spoil(img: np.ndarray, truth: dict, seed: int = 0, only: tuple[str, ...] | None = None) -> tuple[np.ndarray, list[str]]:
    """Помехи, которые встречаются на настоящих снимках миелина. Ответ в truth остаётся верным: ткань не сдвигается.

    glass — серое стекло вместо белого, shade — неровный свет, pale — серое вещество почти такое же тёмное, как белое,
    vessel — сосуд у края среза, roots — обрывки корешков, fold — чёрная складка до вентрального рога, debris — сор и пузыри,
    stitch — кадр склеен из повёрнутых кусков, по углам чисто белое. Без only помехи выбираются случайно, от двух до четырёх.
    """
    rng = np.random.default_rng([seed, 77])
    names = list(only) if only is not None else sorted(rng.choice(TROUBLES, rng.integers(2, 5), replace=False))
    h, w = img.shape[:2]
    ring = lambda g: np.round(np.array(max(getattr(shape(g), "geoms", [shape(g)]), key=lambda q: q.area).exterior.coords)).astype(np.int32)
    edge = ring(truth["cord"])
    body, gray = np.zeros((h, w), np.uint8), np.zeros((h, w), np.uint8)
    cv2.fillPoly(body, [edge], 1)
    cv2.fillPoly(gray, [ring(truth["gray_matter"])], 1)
    out, cx, cy = img.astype(np.float32), *truth["canal_px"]
    dark, u = (40, 46, 54), w / 1000
    if "pale" in names:
        out[gray > 0] = out[gray > 0] * 0.45 + np.array((74, 84, 96)) * 0.55 * rng.uniform(0.9, 1.1)
        out[gray > 0] += cv2.GaussianBlur(rng.normal(0, 60, (h, w)).astype(np.float32), (0, 0), 1.5)[gray > 0][:, None]
    if "glass" in names:
        out[body == 0] *= rng.uniform(0.62, 0.85)
    if "vessel" in names:
        p, r = edge[rng.integers(len(edge))], rng.uniform(25, 45) * u
        far = np.array([p[0] - cx, p[1] - cy]) / np.hypot(p[0] - cx, p[1] - cy)
        cv2.ellipse(out, (p + far * r * 0.8).astype(int).tolist(), (int(r), int(0.8 * r)), 0, 0, 360, dark, max(2, int(6 * u)), cv2.LINE_AA)
    if "roots" in names:
        for _ in range(3):
            p = edge[rng.integers(len(edge))].astype(float)
            far = np.array([p[0] - cx, p[1] - cy]) / np.hypot(p[0] - cx, p[1] - cy)
            q = p + far * rng.uniform(40, 90) * u + rng.normal(0, 25 * u, 2)
            cv2.line(out, p.astype(int).tolist(), q.astype(int).tolist(), dark, max(2, int(rng.uniform(6, 16) * u)), cv2.LINE_AA)
    if "fold" in names:
        side = rng.choice((-1, 1))
        tip = np.array([cx + side * rng.uniform(0.10, 0.16) * w, gray.any(1).nonzero()[0].max() - 0.02 * h])
        low = np.array([tip[0] + side * rng.uniform(0.02, 0.10) * w, h])
        wedge = np.array([tip, low + [0.05 * w, 0], low - [0.05 * w, 0]]).astype(np.int32)
        m = np.zeros((h, w), np.uint8)
        cv2.fillPoly(m, [wedge], 1)
        out[(m & body) > 0] = (18, 20, 22)
    if "debris" in names:
        for _ in range(25):
            p, r = rng.uniform(0, (w, h)), rng.uniform(2, 9) * u
            cv2.circle(out, p.astype(int).tolist(), max(1, int(r)), rng.uniform(60, 170, 3).tolist(), -1 if rng.random() < 0.6 else 2, cv2.LINE_AA)
    if "shade" in names:
        x, y = np.meshgrid(np.linspace(-1, 1, w), np.linspace(-1, 1, h))
        a, b = rng.uniform(-0.16, 0.16, 2)
        out *= (1 + a * x + b * y - 0.08 * (x * x + y * y))[..., None]
    out = np.clip(out, 0, 255).astype(np.uint8)
    if "stitch" in names:
        a = rng.choice((-1, 1)) * rng.uniform(4, 9)
        box = cv2.boxPoints(((w / 2, h / 2), (w * 1.02, h * 1.02), a)).astype(np.int32)
        m = np.zeros((h, w), np.uint8)
        cv2.fillPoly(m, [box], 1)
        out[(m == 0) & (body == 0)] = 255
    return out, names
