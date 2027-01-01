"""Срез, серое вещество и канал сетью. Она училась только на нарисованных срезах: форма взята из открытых источников
(атлас 2022 года, модель Harnie, кошки SPARC 482), а цвет тканей, фон и помехи случайны. Настоящих снимков она не видела.

Сетей три, они одинаковы (U-Net, 2,8 млн весов) и отличаются только началом обучения; ответ — их среднее. Работают через OpenCV, видеокарта не нужна. Как её учили и проверяли: docs/science/quality.md.
"""
from __future__ import annotations

import threading
from functools import lru_cache
from pathlib import Path

import cv2
import numpy as np

MODELS = Path(__file__).parents[1] / "resources" / "models"
SIDE = 512                # сторона квадрата, который видит сеть
FIRST, CLOSE = 1.04, 1.22  # какую часть снимка и среза захватывает квадрат: сначала весь снимок, потом срез с полями
NEAR = 14                 # точек вокруг лучшего места канала: по ним уточняется центр и считается уверенность
_busy = threading.Lock()  # запасная блокировка для OpenCV DNN (если ONNX Runtime не установлен)


@lru_cache(1)
def _nets() -> tuple[str, list]:
    """Использует потокобезопасный ONNX Runtime (если установлен), иначе OpenCV DNN с блокировкой."""
    paths = sorted(MODELS.glob("outline-*.onnx"))
    try:
        import onnxruntime as ort
        opts = ort.SessionOptions()
        opts.intra_op_num_threads = 2
        sessions = []
        for p in paths:
            s = ort.InferenceSession(p.read_bytes(), opts, providers=["CPUExecutionProvider"])
            sessions.append((s, s.get_inputs()[0].name))
        return "ort", sessions
    except ImportError:
        return "cv2", [cv2.dnn.readNetFromONNX(np.fromfile(p, np.uint8)) for p in paths]  # не по пути: в нём могут быть русские буквы


def _ask(square: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Вероятности стекла, белого и серого и карта канала. Среднее по сетям, по снимку и его зеркальному отражению."""
    x = square[..., ::-1].astype(np.float32) / 255
    x = ((x - x.mean((0, 1))) / (x.std() + 0.05)).transpose(2, 0, 1)
    kinds, canal = 0.0, 0.0
    backend, nets = _nets()
    for net in nets:
        for flip in (False, True):
            inp = np.ascontiguousarray((x[..., ::-1] if flip else x)[None])
            if backend == "ort":
                sess, name = net
                y = sess.run(None, {name: inp})[0][0].astype(np.float64)
            else:
                with _busy:
                    net.setInput(inp)
                    y = net.forward()[0].astype(np.float64)
            y = y[..., ::-1] if flip else y
            p = np.exp(y[:3] - y[:3].max(0))
            c = np.exp(y[3] - y[3].max())
            kinds, canal = kinds + p / p.sum(0), canal + c / c.sum()
    n = 2 * len(nets)
    return kinds.transpose(1, 2, 0) / n, canal / n


def _look(img: np.ndarray, x: float, y: float, side: float) -> tuple[np.ndarray, tuple[float, float], float]:
    f = SIDE / side
    there = np.array([[f, 0, -x * f], [0, f, -y * f]])
    soft = cv2.GaussianBlur(img, (0, 0), max(0.01, 0.45 / f)) if f < 1 else img
    p, c = _ask(cv2.warpAffine(soft, there, (SIDE, SIDE), flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE))
    top = np.unravel_index(cv2.GaussianBlur(c, (0, 0), 4).argmax(), c.shape)
    ys, xs = np.mgrid[:SIDE, :SIDE]
    w = c * (np.hypot(ys - top[0], xs - top[1]) < NEAR)
    at = (float((w * xs).sum() / w.sum() / f + x), float((w * ys).sum() / w.sum() / f + y))
    back = cv2.warpAffine(p.astype(np.float32), there, img.shape[1::-1], flags=cv2.INTER_LINEAR | cv2.WARP_INVERSE_MAP, borderValue=(1, 0, 0))
    return back, at, float(w.sum())


def _largest(mask: np.ndarray) -> np.ndarray:
    n, lab, st, _ = cv2.connectedComponentsWithStats(mask.astype(np.uint8))
    return (lab == 1 + np.argmax(st[1:, 4])).astype(np.uint8) if n > 1 else np.zeros(mask.shape, np.uint8)


def _tissue(p: np.ndarray) -> np.ndarray:
    m = _largest(p[..., 0] < 0.5)
    cs, _ = cv2.findContours(m, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)
    return cv2.drawContours(np.zeros_like(m), cs, -1, 1, -1)


def find(img: np.ndarray) -> dict | None:
    """Маски среза и серого вещества и место канала. sure — какая доля карты канала собрана в одном месте."""
    h, w = img.shape[:2]
    side = FIRST * max(h, w)
    p, at, sure = _look(img, (w - side) / 2, (h - side) / 2, side)
    cord = _tissue(p)
    if not cord.any():
        return None
    ys, xs = np.where(cord)
    near = CLOSE * max(np.ptp(xs), np.ptp(ys), 1)
    if not 0.93 * side <= near <= 1.05 * side:  # срез занимает малую часть снимка или выходит к краям: второй взгляд, поближе
        p, at, sure = _look(img, (xs.min() + xs.max() - near) / 2, (ys.min() + ys.max() - near) / 2, near)
        cord = _tissue(p)
    gm = _largest((p[..., 2] > p[..., 1]) & (p[..., 2] > p[..., 0]) & (cord > 0))
    return {"cord": cord, "gm": gm, "canal": at, "sure": sure} if gm.any() else None
