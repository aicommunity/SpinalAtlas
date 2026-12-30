"""Поиск нейронов готовыми сетями: Cellpose-SAM, дополненный StarDist. Нужна установка spinalatlas[worker].

Настройки по умолчанию выбраны на подборочных фрагментах одного среза лаборатории (проверка combined) и для других снимков не проверялись.
"""
from __future__ import annotations

import hashlib
import json
import os
import uuid
from importlib.util import find_spec
from pathlib import Path

import cv2
import numpy as np

from . import io, neurons
from .paths import RESOURCES, resolve

BLOCK = 16  # размеры входа StarDist кратны этому числу
TILE, OVERLAP = 1024, 128  # перекрытие больше области, от которой зависит ответ сети: разбиение на результат не влияет


def catalog() -> dict:
    return json.loads((RESOURCES / "models.json").read_text(encoding="utf-8"))


def missing() -> list[str]:
    """Каких пакетов не хватает для работы сетей."""
    return [n for n in ("torch", "cellpose", "onnxruntime", "stardist") if find_spec(n) is None]


def folders() -> list[Path]:
    """Где искать веса: рабочее пространство, папка поставки (SPINALATLAS_MODELS), папка пользователя, сам пакет."""
    from platformdirs import user_data_path
    extra = os.environ.get("SPINALATLAS_MODELS")
    return [resolve("models"), *([Path(extra)] if extra else []), user_data_path("SpinalAtlas", appauthor=False) / "models", RESOURCES / "models"]


def find_model(name: str, say=None) -> Path:
    """Файл весов с проверенной контрольной суммой. Если его нигде нет — скачивается из первоисточника."""
    m = catalog()[name]
    for folder in folders():
        p = folder / m["file"]
        if p.is_file() and p.stat().st_size == m["size"] and _verified(p, m["sha256"]):
            return p
    return download_model(name, say)


def _verified(p: Path, want: str) -> bool:
    """Сумма большого файла считается один раз, дальше хватает размера и времени изменения."""
    if p.is_relative_to(RESOURCES):
        return True  # файл самого пакета
    s = p.stat()
    note, stamp = p.with_name(p.name + ".ok"), f"{want} {s.st_size} {s.st_mtime_ns}"
    try:
        if note.read_text() == stamp:
            return True
    except OSError:
        pass
    if io.sha256(p.resolve()) != want:
        return False
    try:
        note.write_text(stamp)
    except OSError:  # папка только для чтения
        pass
    return True


def download_model(name: str, say=None) -> Path:
    import httpx
    m, folder = catalog()[name], folders()[-2]
    if not m.get("url"):
        raise FileNotFoundError(f"нет файла весов {m['file']}: положите его в папку models рабочего пространства")
    folder.mkdir(parents=True, exist_ok=True)
    part, h, done = folder / f"{m['file']}.{uuid.uuid4().hex}.part", hashlib.sha256(), 0
    try:
        with httpx.stream("GET", m["url"], follow_redirects=True, timeout=60) as r, open(part, "wb") as f:
            r.raise_for_status()
            for block in r.iter_bytes(1 << 20):
                h.update(block)
                f.write(block)
                done += len(block)
                if say:
                    say(0.1 * done / m["size"], f"Загрузка весов {m['title']}: {done >> 20} из {m['size'] >> 20} МБ")
        if h.hexdigest() != m["sha256"]:
            raise RuntimeError(f"веса {m['title']} скачались повреждёнными, повторите задачу")
        os.replace(part, folder / m["file"])
    finally:
        part.unlink(missing_ok=True)
    return folder / m["file"]


def fill_margins(img: np.ndarray) -> np.ndarray:
    """Чёрные и белые поля склейки заливаются цветом фона, иначе они сбивают нормализацию яркости в сетях."""
    empty = ((img.max(2) <= 12) | (img.min(2) >= 250)).astype(np.uint8)
    n, lab, st, _ = cv2.connectedComponentsWithStats(empty)
    big = np.isin(lab, [i for i in range(1, n) if st[i, 4] > 2e-3 * empty.size])
    big = cv2.dilate(big.astype(np.uint8), np.ones((9, 9), np.uint8)) > 0
    out = img.copy()
    if (~big).any():
        out[big] = np.median(img[~big][::97], axis=0)
    return out


def cellpose(rgb: np.ndarray, size: float, prob: float, weights: Path) -> np.ndarray:
    import torch
    from cellpose import models
    net = models.CellposeModel(gpu=torch.cuda.is_available(), pretrained_model=str(weights))
    return net.eval(rgb, diameter=size, cellprob_threshold=prob, batch_size=4)[0].astype(np.int32)


def _tiles(n: int):
    """Участки оси: что читать и какую часть ответа взять. Все границы кратны BLOCK."""
    step = TILE - 2 * OVERLAP
    starts = range(0, max(n - 2 * OVERLAP, 1), step)
    for k, s in enumerate(starts):
        e = min(s + TILE, n)
        lo, hi = 0 if k == 0 else s + OVERLAP, n if e == n else e - OVERLAP
        yield s, e, lo, hi
        if e == n:
            return


def stardist(rgb: np.ndarray, size: float, prob: float, weights: Path, say=None) -> np.ndarray:
    """То же, что StarDist2D.predict_instances, но без TensorFlow: сеть в ONNX, сборка клеток — из пакета stardist."""
    import onnxruntime as ort
    from stardist.geometry import polygons_to_label
    from stardist.nms import non_maximum_suppression_sparse
    x = rgb.astype(np.float32)
    lo, hi = np.percentile(x[::8, ::8], [1, 99.8], axis=(0, 1))
    x = (x - lo) / np.maximum(hi - lo, 1e-6)
    s = 20.0 / size  # сеть обучена на ядрах H&E диаметром около 20 px
    x = cv2.resize(x, None, fx=s, fy=s, interpolation=cv2.INTER_AREA if s < 1 else cv2.INTER_CUBIC).astype(np.float32)
    h, w = x.shape[:2]
    if min(h, w) < BLOCK:
        raise ValueError("снимок слишком мал для поиска клеток такого размера")
    x = np.pad(x, ((0, -h % BLOCK), (0, -w % BLOCK), (0, 0)), mode="reflect")
    opts = ort.SessionOptions()
    opts.intra_op_num_threads = max(1, min(8, (os.cpu_count() or 2) // 2))
    net = ort.InferenceSession(str(weights), opts, providers=["CPUExecutionProvider"])
    rows, cols = list(_tiles(x.shape[0])), list(_tiles(x.shape[1]))
    probs, dists, points = [], [], []
    for i, (y0, y1, ya, yb) in enumerate(rows):
        if say:
            say(i / len(rows), "StarDist")
        for x0, x1, xa, xb in cols:
            p, d = net.run(["prob", "dist"], {"image": x[None, y0:y1, x0:x1]})
            cut = np.s_[0, (ya - y0) // 2:(yb - y0) // 2, (xa - x0) // 2:(xb - x0) // 2]  # ответ вдвое мельче входа
            p, d = p[cut][..., 0], np.maximum(1e-3, d[cut])
            ok = p > prob
            at = np.argwhere(ok) + [ya // 2, xa // 2]
            inner = ((at >= 2) & (at < np.array(x.shape[:2]) // 2 - 2)).all(1)  # у самого края сеть ненадёжна
            probs.append(p[ok][inner]), dists.append(d[ok][inner]), points.append(at[inner] * 2)
    p, d, at = np.concatenate(probs), np.concatenate(dists), np.concatenate(points)
    inside = (at < [h, w]).all(1)
    p, d, at = p[inside], d[inside], at[inside]
    if not len(p):
        return np.zeros(rgb.shape[:2], np.int32)
    at, p, d, _ = non_maximum_suppression_sparse(d, p, at, nms_thresh=0.3)
    lab = polygons_to_label(d, at, prob=p, shape=(h, w))
    return cv2.resize(lab.astype(np.uint16) if lab.max() < 65536 else lab.astype(np.float32), rgb.shape[1::-1], interpolation=cv2.INTER_NEAREST).astype(np.int32)


def segment_file(image: Path, out: Path, params: dict, say) -> dict:
    """Находит клетки и пишет cells.npz: labels — номер клетки в каждом пикселе, source — какая сеть её нашла."""
    if gone := missing():
        raise RuntimeError(f"не установлены пакеты: {', '.join(gone)}. Нужна установка spinalatlas[worker]")
    say(0.01, "Проверка весов")
    weights = {n: find_model(n, say) for n in ("cellpose", "stardist")}
    img = io.imread(image)
    rgb = fill_margins(img)[..., ::-1]
    say(0.15, "Cellpose")
    a = cellpose(rgb, params["cellpose_size"], params["cellpose_prob"], weights["cellpose"])
    say(0.7, "StarDist")
    b = stardist(rgb, params["stardist_size"], params["stardist_prob"], weights["stardist"], lambda f, _: say(0.7 + 0.2 * f, "StarDist"))
    say(0.92, "Объединение клеток")
    dark = neurons.darkness(img)
    scale = neurons.contrast(img, neurons.valid_area(img, 40), dark=dark)
    lab, source = neurons.combine(neurons._relabel(a, params["min_area"]), neurons._relabel(b, params["min_area"]), dark, scale, params["min_dark"], params["overlap"])
    if lab.max() == 0:
        raise RuntimeError("не найдено ни одной клетки: проверьте размер клетки и окраску снимка")
    np.savez_compressed(out / "cells.npz", labels=lab.astype(np.uint16 if lab.max() < 65536 else np.int32), source=source)
    centers, area = neurons.centers(lab)
    with open(out / "cells.csv", "w", encoding="utf-8-sig", newline="") as f:
        f.write("id,x_px,y_px,area_px,source\n")
        f.writelines(f"{i + 1},{c[0]:.1f},{c[1]:.1f},{int(s)},{('cellpose', 'stardist')[k]}\n" for i, (c, s, k) in enumerate(zip(centers, area, source)))
    view = img.copy()
    edge = (lab != np.roll(lab, 1, 0)) | (lab != np.roll(lab, 1, 1))
    view[cv2.dilate(edge.astype(np.uint8), np.ones((3, 3), np.uint8)) > 0] = (0, 200, 255)
    z = min(1, 2400 / max(view.shape[:2]))
    io.imwrite(out / "cells.jpg", cv2.resize(view, None, fx=z, fy=z, interpolation=cv2.INTER_AREA))
    say(1.0, "Готово")
    print(f"клеток: {lab.max()}, из них добавил StarDist: {int(source.sum())}")
    return {"cells": int(lab.max()), "from_stardist": int(source.sum()), "median_area_px": float(np.median(area)), "preview": "cells.jpg"}
