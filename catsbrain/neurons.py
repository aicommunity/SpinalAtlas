"""Нейроны. Пока: совмещение двух панорам одного среза и пороговый счёт как нижняя планка качества."""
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
