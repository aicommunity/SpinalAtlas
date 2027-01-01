"""Срез, серое вещество и канал на трудных снимках: серый фон, склейка из кусков, бледная окраска, складки, прилипшие сосуды.

Порядок: ткань отделяется от стекла по отличию от фона у краёв кадра; внутри неё серое вещество ищется несколькими порогами;
из получившихся масок берётся похожая на бабочку, симметричная и с самым резким краем. Размеры заданы долями ширины среза
или для снимка шириной 1047 px, как в segment.

Числа подобраны на девяти снимках восьми животных, обведённых вручную не гистологом. Они же измерены: см. docs/science/quality.md.
"""
from __future__ import annotations

from functools import lru_cache

import cv2
import numpy as np
from skimage.filters import threshold_multiotsu

from . import align, atlas, level
from .segments import BUILTIN

GRAY_SHARE = (0.07, 0.72)           # доля серого вещества в срезе (legacy v1)
GRAY_SHARE_ADAPTIVE = (0.07, 0.85)  # расширенный верхний порог для новорождённых котят P0–P7 (v2)
FAR, UNEVEN = 0.40, 0.90   # дальше от всех форм атласа или менее симметрично — не бабочка. Верные контуры: до 0,34 и от 0,94
SOLIDITY = 0.94            # выпуклый овал без вырезов рогов (в атласе двусторонняя сплошность ≤ 0,84) — не бабочка
CANAL = 0.75               # на какой глубине серой спайки лежит канал, если его не видно


def _disk(r: int) -> np.ndarray:
    return cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * r + 1, 2 * r + 1))


def _largest(mask: np.ndarray) -> np.ndarray:
    n, lab, st, _ = cv2.connectedComponentsWithStats(mask.astype(np.uint8))
    return (lab == 1 + np.argmax(st[1:, 4])).astype(np.uint8) if n > 1 else np.zeros(mask.shape, np.uint8)


def _filled(mask: np.ndarray) -> np.ndarray:
    cs, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)
    out = np.zeros_like(mask)
    if cs:
        cv2.drawContours(out, [max(cs, key=cv2.contourArea)], -1, 1, -1)
    return out


def _lab(img: np.ndarray, sigma: float) -> np.ndarray:
    return cv2.GaussianBlur(cv2.cvtColor(img, cv2.COLOR_BGR2LAB), (0, 0), sigma).astype(np.float32)


@lru_cache(4)
def _shapes(atlas_dir: str = BUILTIN) -> list[dict]:
    return [level.from_atlas(v) for v in atlas.load(atlas_dir).values()]


def width(mask: np.ndarray) -> int:
    return int(mask.any(0).sum())


def tissue(img: np.ndarray, *, adaptive: bool = False) -> np.ndarray:
    """Срез вместе с тем, что к нему плотно прилегает. Фон берётся у краёв кадра, кроме чисто белых углов склейки (и чёрных рамок при adaptive=True)."""
    lab = _lab(img, 2)
    rim = np.ones(lab.shape[:2], bool)
    rim[18:-18, 18:-18] = False
    blank = (lab[..., 0] > 250) | (lab[..., 0] < 4) if adaptive else (lab[..., 0] > 250)
    rim &= ~blank
    glass = np.median(lab[rim], 0) if rim.sum() > 800 else np.array([255, 128, 128.0])
    d = np.linalg.norm((lab - glass) * [1, 2, 2], axis=2)
    d[blank] = 0
    t, _ = cv2.threshold(np.clip(d, 0, 255).astype(np.uint8), 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    raw = (d > 0.6 * t).astype(np.uint8)
    if adaptive:
        w = max(120, width(_largest(raw)))
        r_close = max(6, min(18, int(round(0.020 * w))))
        r_open = max(10, min(38, int(round(0.042 * w))))
    else:
        r_close, r_open = 18, 38
    m = _filled(_largest(cv2.morphologyEx(raw, cv2.MORPH_CLOSE, _disk(r_close))))
    return _filled(_largest(cv2.morphologyEx(m, cv2.MORPH_OPEN, _disk(r_open))))


class Axis:
    """Ось зеркальной симметрии маски: точка на ней, наклон в градусах и доля маски, совпавшая с отражением."""

    def __init__(self, mask: np.ndarray, small: int = 260, max_deg: float = align.MAX_TILT_DEG):
        self.same, self.tilt, self.at = align.symmetry_axis(mask, small=small, max_deg=max_deg)
        self.m = cv2.getRotationMatrix2D(self.at, self.tilt, 1)
        self.inv = cv2.invertAffineTransform(self.m)
        self.x = int(round(self.at[0]))

    def upright(self, img: np.ndarray, how: int = cv2.INTER_NEAREST) -> np.ndarray:
        return cv2.warpAffine(img, self.m, img.shape[1::-1], flags=how)

    def back(self, x: float, y: float) -> tuple[float, float]:
        q = self.inv @ [x, y, 1]
        return float(q[0]), float(q[1])

    def bridge(self, up: np.ndarray) -> tuple[int, int] | None:
        """Верх и низ серой спайки на срединной линии выпрямленной маски."""
        ys = np.where(up[:, max(0, self.x - 4):self.x + 5].mean(1) > 0.5)[0]
        if not len(ys):
            return None
        r = max(np.split(ys, np.where(np.diff(ys) > 12)[0] + 1), key=len)
        return int(r[0]), int(r[-1])


def no_tongue(gm: np.ndarray, wide: float) -> np.ndarray:
    """Без язычка у вентральной щели: в его строках светлое есть только у самой срединной линии, а по бокам белое вещество."""
    ax = Axis(gm)
    up = ax.upright(gm)
    b = ax.bridge(up)
    if b is None:
        return gm
    cut = np.zeros_like(up)
    for y in range((b[0] + b[1]) // 2, b[1] + 1):
        if not up[y, max(0, ax.x - 3):ax.x + 4].any():
            continue
        dark = np.where(up[y] == 0)[0]
        left, right = dark[dark < ax.x], dark[dark > ax.x]
        lo, hi = left.max() if len(left) else 0, right.min() if len(right) else up.shape[1]
        if hi - lo < wide:
            cut[y, lo:hi + 1] = 1
    cut = cv2.dilate(cut, np.ones((5, 3), np.uint8))
    return _largest(gm & (1 - cv2.warpAffine(cut, ax.inv, gm.shape[::-1], flags=cv2.INTER_NEAREST)))


def judge(gm: np.ndarray, cord: np.ndarray, atlas_dir: str = BUILTIN, *, metric: str = "iou_shape") -> dict | None:
    """Насколько маска похожа на бабочку. Канал при этом ставится на его обычное место по серой спайке."""
    if not gm.any() or not cord.any():
        return None
    ax = Axis(gm)
    up = ax.upright(gm)
    b = ax.bridge(up)
    if b is None:
        return None
    y = b[0] + CANAL * (b[1] - b[0])
    sides = [level.from_masks(up, up, (ax.at[0], y), s) for s in ("left", "right")]
    if not all(np.isfinite(s["fraction"]) for s in sides):
        return None
    cs, _ = cv2.findContours(gm.astype(np.uint8), cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)
    if cs:
        c = max(cs, key=cv2.contourArea)
        ha = cv2.contourArea(cv2.convexHull(c))
        solidity = float(cv2.contourArea(c) / ha) if ha > 0 else 1.0
    else:
        solidity = 1.0
    return {"far": float(level.distance(sides, _shapes(atlas_dir), metric).min(1).mean()), "same": ax.same, "share": float(gm.sum() / cord.sum()),
            "solidity": solidity, "axis": ax, "bridge": b, "canal": ax.back(ax.at[0], y)}


def possible(j: dict | None, *, adaptive: bool = False) -> bool:
    lo, hi = GRAY_SHARE_ADAPTIVE if adaptive else GRAY_SHARE
    return j is not None and lo <= j["share"] <= hi


def good(j: dict | None, *, adaptive: bool = False) -> bool:
    return possible(j, adaptive=adaptive) and j["far"] <= FAR and j["same"] >= UNEVEN and j.get("solidity", 0.0) <= SOLIDITY


def in_place(at, j: dict, wide: float) -> bool:
    """Лежит ли найденный канал на срединной линии внутри серой спайки."""
    if at is None:
        return False
    x, y = j["axis"].m @ [*at, 1]
    return abs(x - j["axis"].at[0]) <= 0.05 * wide and j["bridge"][0] - 3 <= y <= j["bridge"][1] + 3


def canal(img: np.ndarray, gm: np.ndarray, j: dict, wide: float) -> tuple[float, float] | None:
    """Просвет канала на снимке: светлые и тёмные пятна на срединной линии внутри серой спайки, части одной щели складываются."""
    ax, (top, low) = j["axis"], j["bridge"]
    light = cv2.GaussianBlur(ax.upright(cv2.cvtColor(img, cv2.COLOR_BGR2LAB)[..., 0], cv2.INTER_LINEAR), (0, 0), 1.5)
    k, w, y0, high = _disk(max(6, int(0.018 * wide))), max(1, int(0.03 * wide)), max(0, top - 2), max(1, low - top)
    where = np.s_[y0:low + 3, max(0, ax.x - w):ax.x + w + 1]
    area = light[where].astype(float)
    if not area.size:
        return None
    noise, parts = max(4.0, 1.5 * float(np.median(np.abs(area - np.median(area))))), []
    for op in (cv2.MORPH_TOPHAT, cv2.MORPH_BLACKHAT):
        q = cv2.morphologyEx(light, op, k)[where].astype(float)
        n, lab, st, c = cv2.connectedComponentsWithStats((q > max(2.5 * noise, 0.5 * np.percentile(q, 99))).astype(np.uint8))
        for i in range(1, n):
            _, y, bw, bh, a = st[i]
            if a < 4e-5 * wide * wide or bh > 0.8 * high or (bw > 1.6 * bh and bw > 0.03 * wide):
                continue
            usual = np.exp(-2 * abs(c[i][0] - w) / w - (((y + bh / 2) / high - 0.65) / 0.35) ** 2)
            parts.append((float(q[lab == i].sum() * usual), float(c[i][0]), int(y), int(y + bh)))
    if not parts:
        return None
    first, *rest = sorted(parts, reverse=True)
    x, lo, hi = first[1:]
    while near := next((q for q in rest if abs(q[1] - x) < 0.012 * wide and q[2] < hi + 0.02 * wide and q[3] > lo - 0.02 * wide and q[0] > 0.1 * first[0]), None):
        rest.remove(near)
        lo, hi = min(lo, near[2]), max(hi, near[3])
    at = ax.back(x + max(0, ax.x - w), (lo + hi) / 2 + y0)
    return at if np.hypot(at[0] - j["canal"][0], at[1] - j["canal"][1]) < 0.08 * wide else None


def _masks(img: np.ndarray, cord: np.ndarray, *, adaptive: bool = False):
    """Возможные маски серого вещества. Два размытия: мелкое бережёт край, крупное сглаживает зернистую ткань."""
    if adaptive:
        w = max(120, width(cord))
        r_erode = max(4, min(12, int(round(0.013 * w))))
        r_open = max(3, min(6, int(round(0.007 * w))))
        r_close = max(4, min(9, int(round(0.010 * w))))
    else:
        r_erode, r_open, r_close = 12, 6, 9
    inner = cv2.erode(cord, _disk(r_erode)) > 0
    if inner.sum() < 5000:
        return
    for sigma in (2, 5):
        light = _lab(img, sigma)[..., 0]
        v = light[inner]
        v = np.clip(v, *np.percentile(v, [2, 97])).astype(np.uint8)
        steps = [cv2.threshold(v.reshape(-1, 1), 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)[0]]
        if len(np.unique(v)) > 3:
            steps += list(threshold_multiotsu(v, 3))
        for t in steps:
            m = _largest(cv2.morphologyEx((inner & (light > t)).astype(np.uint8), cv2.MORPH_OPEN, _disk(r_open)))
            if m.any():
                yield 1 - _largest(1 - cv2.morphologyEx(m, cv2.MORPH_CLOSE, _disk(r_close)))


def find(img: np.ndarray, cord: np.ndarray | None = None, atlas_dir: str = BUILTIN, *, adaptive: bool = False) -> dict | None:
    """Лучшая из возможных масок. seen — виден ли канал на снимке; если нет, поставлено его обычное место."""
    cord = tissue(img, adaptive=adaptive) if cord is None else cord
    if not cord.any():
        return None
    light, wide, found = _lab(img, 3)[..., 0], width(cord), []
    slope = np.hypot(cv2.Sobel(light, cv2.CV_32F, 1, 0), cv2.Sobel(light, cv2.CV_32F, 0, 1))
    metric = "iou_stretch" if adaptive else "iou_shape"
    for m in _masks(img, cord, adaptive=adaptive):
        m = no_tongue(m, 0.1 * wide)
        j = judge(m, cord, atlas_dir, metric=metric)
        if possible(j, adaptive=adaptive):
            cs, _ = cv2.findContours(m, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)
            q = max(cs, key=len)[:, 0]
            found.append((j, m, float(slope[q[:, 1], q[:, 0]].mean())))
    if not found:
        return None
    top = max(s for _, _, s in found)
    j, gm, _ = min(found, key=lambda q: q[0]["far"] + 0.5 * (1 - q[0]["same"]) + 0.4 * (1 - (q[2] / top if top > 0 else 0.0)))
    at = canal(img, gm, j, wide)
    return {"cord": cord, "gm": gm, "canal": at or j["canal"], "seen": at is not None, "judge": j}
