"""Учебные снимки. Рисуются при первом обращении и одинаковы на всех машинах. Трудности в них нарочные, ответ известен точно.

Имя файла уровень не выдаёт: его ученик должен найти сам.
"""
from __future__ import annotations

import json
import os
import uuid
from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np

from ..core import io, synthetic
from ..core.regions import A1

UM_PER_PX = 4.0


@dataclass(frozen=True)
class Scene:
    position: str
    stain: str
    seed: int
    um: float = UM_PER_PX
    lying: int = 0  # на сколько четвертей против часовой стрелки снимок нужно повернуть, чтобы срез встал верно
    blot: tuple[int, int, int] | None = None  # пятно, которое портит контур: сдвиг от канала и радиус
    bar_um: int = 0  # линейка, впечатанная в снимок
    seam: int = 0  # видимая граница V–VI слева, на столько пикселей ниже найденной по атласу
    thinned: float = 0.0  # доля нейронов вентрального рога, которых не стало
    specks: int = 0  # соринки, похожие на клетки


SERIES = {
    **{f"cat9-{n}": Scene(p, "myelin", 7) for n, p in enumerate(("C6_M", "C8_M", "T2_R", "T3_C", "T5_C", "T8_R", "L4_M"), 1)},
    # Новое имя отделяет рисунок от закэшированной копии cat4-1 из прежних сборок.
    "cat9-8b": Scene("L5_M", "myelin", 17),
}

SCENES = {
    "training-myelin": Scene("L4_M", "myelin", 3), "training-neun": Scene("L5_M", "neun", 11),  # для заданий разработчика
    "cat1-1": Scene("L4_M", "myelin", 3, bar_um=0),
    "cat2-1": Scene("L5_M", "myelin", 21, um=5.0, bar_um=1000), "cat2-2": Scene("L6_M", "myelin", 22, um=5.0, lying=2),
    "cat3-1": Scene("C6_M", "myelin", 3, blot=(330, 60, 190)),
    "cat4-1": Scene("L5_M", "myelin", 7), "cat4-2": Scene("L2_C", "myelin", 7),
    "cat5-1": Scene("L6_R", "myelin", 7),
    "cat6-1": Scene("L5_M", "myelin", 41, seam=14),
    "cat7-1": Scene("L5_M", "neun", 11, um=2.0, specks=4),
    "cat8-1": Scene("L6_M", "myelin", 8),
    # При зерне 8 на калибровке 0.0.4 форма L6_M смещается к C7. Новое имя отделяет рисунок от кэша прежних учебных копий.
    "cat8-1b": Scene("L6_M", "myelin", 11),
    **SERIES,
    **{f"cat{10 + a}-{n}": Scene(p, "neun", 100 + 10 * a + n, thinned=t) for a, t in ((0, 0.0), (1, 0.0), (2, 0.45), (3, 0.45)) for n, p in ((1, "L5_M"), (2, "L6_M"))},
    "cat14-1": Scene("C7_M", "neun", 12, um=2.0, specks=3),
    "cat15-1": Scene("L4_M", "myelin", 5),
    "cat16-1": Scene("L4_M", "myelin", 9, lying=1),
    "final-1": Scene("C8_M", "myelin", 31), "final-2": Scene("L5_M", "myelin", 32, lying=1),
    # При зерне 33 после обводки возможен отказ по геометрии IML. Новое имя не затронет прежние учебные копии.
    "final-3b": Scene("L4_M", "myelin", 34, blot=(330, 60, 190)),
}


def _turned(x: float, y: float, quarter: int, w: int, h: int) -> tuple[float, float]:
    for _ in range(quarter % 4):
        x, y, w, h = y, w - 1 - x, h, w
    return round(x, 2), round(y, 2)


def _seam(img: np.ndarray, truth: dict, down: int) -> list:
    """Видимая граница: верхний край пластины VI слева, сдвинутый вниз."""
    ring = max((np.array(f["geometry"]["coordinates"][0]) for f in truth["regions"]["features"] if f["properties"] == {"name": "VI", "side": "left"}), key=len)
    lo, wide = ring[:, 0].min(), np.ptp(ring[:, 0])
    xs = np.linspace(lo + 0.05 * wide, lo + 0.84 * wide, 40)  # без краёв: там граница поворачивает вдоль контура
    line = []
    for x in xs:
        cut = [a[1] + (x - a[0]) * (b[1] - a[1]) / (b[0] - a[0]) for a, b in zip(ring[:-1], ring[1:]) if (a[0] <= x) != (b[0] <= x)]
        if cut:
            line.append([float(x), float(min(cut) + down * np.sin(np.pi * (x - xs[0]) / (xs[-1] - xs[0])) ** 0.6)])
    cv2.polylines(img, [np.round(np.array(line) * 16).astype(np.int32)], False, (112, 154, 182), 4, cv2.LINE_AA, 4)  # темнее серого вещества, но светлее белого: контур она рвать не должна
    return line


def draw(s: Scene) -> tuple[np.ndarray, dict]:
    img, truth = synthetic.section(s.position, s.stain, s.seed, s.um)
    rng = np.random.default_rng(1000 + s.seed)
    if s.thinned:  # нейроны стираются с рисунка так же, как исчезли бы на настоящем срезе
        keep = []
        for q in truth["neurons"]:
            if A1.get(q["region"]) == "вентральный рог" and rng.random() < s.thinned:
                cv2.circle(img, (round(q["x"]), round(q["y"])), int(np.ceil(1.5 * q["r_um"] / s.um)) + 1, (214, 219, 224), -1)
            else:
                keep.append(q)
        truth["neurons"] = keep
    cx, cy = truth["canal_px"]
    if s.blot:
        cv2.circle(img, (int(cx + s.blot[0]), int(cy + s.blot[1])), s.blot[2], (60, 40, 40), -1, cv2.LINE_AA)
    if s.seam:
        truth["seam"] = _seam(img, truth, s.seam)
    if s.specks:
        every = np.array([[q["x"], q["y"]] for q in truth["neurons"]])
        truth["specks"], r = [], 26 / s.um
        for q in rng.permutation([[q["x"] + 30, q["y"] + 14] for q in truth["neurons"] if q["region"] == "VII"]):
            x, y = float(q[0]), float(q[1])
            # соринка лежит отдельно: иначе её точку не отличить от точки соседней клетки
            if np.hypot(*(every - q).T).min() < 30 or any(np.hypot(x - a, y - b) < 80 for a, b in truth["specks"]):
                continue
            if len(truth["specks"]) == s.specks:
                break
            cv2.fillPoly(img, [np.round((np.array([[-1.2, -0.3], [0.1, -1.1], [1.3, 0.2], [0.2, 0.4], [-0.4, 1.2]]) * r + [x, y]) * 16).astype(np.int32)], (30, 24, 20), cv2.LINE_AA, 4)
            truth["specks"].append([round(x, 1), round(y, 1)])
    if s.bar_um:
        n, h, w = round(s.bar_um / s.um), *img.shape[:2]
        img[h - 46:h - 36, w - 40 - n:w - 40] = (20, 20, 20)
        cv2.putText(img, f"{s.bar_um} um", (w - 40 - n, h - 54), 0, 0.8, (20, 20, 20), 2, cv2.LINE_AA)
        truth["bar"] = {"um": s.bar_um, "ends": [[w - 40 - n, h - 41], [w - 40, h - 41]]}
    truth["lying"] = s.lying
    if s.lying:
        h, w = img.shape[:2]
        img = np.ascontiguousarray(np.rot90(img, -s.lying))
        for q in truth["neurons"]:
            q["x"], q["y"] = _turned(q["x"], q["y"], -s.lying, w, h)
    return img, truth


def names() -> list[str]:
    return [f"{k}.png" for k in SCENES]


def sample(root: Path, name: str) -> Path:
    p = root / "samples" / name
    if not p.exists():
        img, truth = draw(SCENES[name.removesuffix(".png")])
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_name(f"{uuid.uuid4().hex}.png")
        io.imwrite(tmp, img)
        p.with_suffix(".truth.json").write_text(json.dumps(truth), encoding="utf-8")
        os.replace(tmp, p)
    return p


def truth(root: Path, name: str) -> dict:
    """Ответ. gray_matter, regions и seam — в пикселях правильно лежащего среза, neurons — в пикселях файла."""
    return json.loads(sample(root, name).with_suffix(".truth.json").read_text(encoding="utf-8"))
