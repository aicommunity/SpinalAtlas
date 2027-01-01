"""Поиск нейронов готовыми сетями: Cellpose-SAM, дополненный StarDist. Нужна установка spinalatlas[worker].

Настройки по умолчанию выбраны на подборочных фрагментах одного среза лаборатории (проверка combined) и для других снимков не проверялись.
Поддерживает потоковый тайлинг крупных панорам (WSI > 4096 px) с удержанием пиковой памяти < 2 ГБ.
"""
from __future__ import annotations

import gc
import hashlib
import json
import os
import tempfile
import uuid
from importlib.util import find_spec
from pathlib import Path

import cv2
import numpy as np

from . import io, wsi
from .paths import RESOURCES, resolve

BLOCK = 16  # размеры входа StarDist кратны этому числу
TILE, OVERLAP = 1024, 128  # базовый тайл и минимальное перекрытие
_STREAM_PIXELS = 4_000_000  # выше ~2000×2000 normalize_local и stardist идут потоково по тайлам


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


def resolve_sizes(params: dict) -> tuple[float, float, int]:
    """Размеры клеток в пикселях: если задан масштаб um_per_px и физические параметры (_um / _um2),
    они пересчитываются в пиксели; иначе используются ручные значения в пикселях."""
    um = params.get("um_per_px")
    cp = float(params["cellpose_size"])
    sd = float(params["stardist_size"])
    ma = int(params["min_area"])
    if um and um > 0:
        if params.get("cellpose_size_um"):
            cp = float(np.clip(float(params["cellpose_size_um"]) / um, 5.0, 300.0))
        if params.get("stardist_size_um"):
            sd = float(np.clip(float(params["stardist_size_um"]) / um, 5.0, 300.0))
        if params.get("min_area_um2"):
            ma = max(4, int(round(float(params["min_area_um2"]) / (um * um))))
    return cp, sd, ma


def tile_overlap(cell_size: float, tile: int | None = None) -> tuple[int, int]:
    """Адаптивные (размер тайла, перекрытие), кратные BLOCK: перекрытие >= 2.5 диаметра клетки,
    чтобы даже крупные мотонейроны не обрезались на швах тайлов."""
    base_tile = TILE if tile is None else int(tile)
    raw = max(OVERLAP, int(np.ceil(2.5 * max(float(cell_size), 1.0) / BLOCK)) * BLOCK)
    eff_tile = max(base_tile, min(2048, ((4 * raw + BLOCK - 1) // BLOCK) * BLOCK))
    eff_tile = max(4 * BLOCK, (eff_tile // BLOCK) * BLOCK)
    ov = min(raw, (eff_tile // 2 - BLOCK) // BLOCK * BLOCK)
    ov = max(BLOCK, ov)
    return eff_tile, ov


def normalize_local(rgb: np.ndarray, valid: np.ndarray | None = None) -> np.ndarray:
    """Локальное выравнивание освещённости и устойчивая к полям склейки нормализация яркости (uint8 0..255).

    Выравнивает градиенты освещения разных склеек нормированной свёрткой по рабочей ткани
    и считает квантили строго внутри ткани, чтобы поля стекла не сдвигали контраст между панорамами.
    На крупных панорамах работает полосами без выделения полного float32-кадра.
    """
    h, w = rgb.shape[:2]
    if h * w > _STREAM_PIXELS:
        src = wsi.TiledSource.from_array(rgb, is_rgb=True)
        model = wsi.IlluminationModel.from_source(src, valid_low=valid, fill_margins_enabled=False)
        out = np.empty((h, w, 3), dtype=np.uint8)
        for y0 in range(0, h, TILE):
            y1 = min(h, y0 + TILE)
            for x0 in range(0, w, TILE):
                x1 = min(w, x0 + TILE)
                out[y0:y1, x0:x1] = model.normalize_tile(src.read_bgr(y0, y1, x0, x1), y0, y1, x0, x1)
        return out

    x = rgb.astype(np.float32)
    mask = valid if valid is not None and valid.any() else np.ones((h, w), bool)
    f = min(1.0, 256.0 / max(h, w, 1))
    sw, sh = max(8, round(w * f)), max(8, round(h * f))
    small = cv2.resize(x, (sw, sh), interpolation=cv2.INTER_AREA)
    m_small = cv2.resize(mask.astype(np.float32), (sw, sh), interpolation=cv2.INTER_AREA)
    valid_s = m_small > 0.5
    k = max(9, (min(sh, sw) // 10) | 1)
    ker = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (k, k))
    sigma = max(3.0, k / 2.0)
    w_blur = np.maximum(cv2.GaussianBlur(valid_s.astype(np.float32), (0, 0), sigma), 1e-4)
    ch_bg = []
    for c in range(3):
        ch = small[..., c]
        closed = cv2.morphologyEx(np.where(valid_s, ch, 0.0), cv2.MORPH_CLOSE, ker)
        ch_bg.append(cv2.GaussianBlur(np.where(valid_s, closed, 0.0), (0, 0), sigma) / w_blur)
    bg = cv2.resize(np.stack(ch_bg, axis=-1), (w, h), interpolation=cv2.INTER_CUBIC)
    ref_bg = np.median(bg[mask][::max(1, int(mask.sum() // 5000))], axis=0)
    flat = x * (ref_bg / np.maximum(bg, 15.0))
    sample = flat[mask][::max(1, int(mask.sum() // 20000))]
    lo, hi = np.percentile(sample, [1.0, 99.0], axis=0)
    norm = (flat - lo) / np.maximum(hi - lo, 1.0)
    return np.clip(norm * 255.0, 0.0, 255.0).astype(np.uint8)


def _merge_tile_masks(canvas: np.ndarray, tile_lab: np.ndarray, y0: int, x0: int, ya: int, yb: int, xa: int, xb: int, h: int, w: int, next_id: int | None = None) -> int:
    """Вклеивает клетки тайла в общую маску с дедупликацией по перекрытию на швах."""
    if next_id is None:
        next_id = int(canvas.max()) + 1
    sub = tile_lab[ya - y0:yb - y0, xa - x0:xb - x0]
    if not sub.any():
        return next_id
    # Исключаем обрезанные клетки, касающиеся внешнего края всего тайла (не края всего снимка)
    th, tw = tile_lab.shape
    cut_ids: set[int] = set()
    if y0 > 0:
        cut_ids.update(np.unique(tile_lab[0, :]).tolist())
    if y0 + th < h:
        cut_ids.update(np.unique(tile_lab[-1, :]).tolist())
    if x0 > 0:
        cut_ids.update(np.unique(tile_lab[:, 0]).tolist())
    if x0 + tw < w:
        cut_ids.update(np.unique(tile_lab[:, -1]).tolist())
    cut_ids.discard(0)

    ys, xs = np.nonzero(tile_lab)
    if not len(ys):
        return next_id
    vals = tile_lab[ys, xs]
    counts = np.bincount(vals)
    ids = np.flatnonzero(counts[1:]) + 1
    cy = np.bincount(vals, weights=ys.astype(np.float64))[ids] / counts[ids] + y0
    cx = np.bincount(vals, weights=xs.astype(np.float64))[ids] / counts[ids] + x0
    # Берём только клетки, чей центр лежит внутри зоны ответственности этого тайла [ya..yb, xa..xb)
    keep = {int(cid) for cid, y, x in zip(ids, cy, cx) if cid not in cut_ids and ya <= y < yb and xa <= x < xb}
    if not keep:
        return next_id
    order = np.argsort(vals, kind="mergesort")
    v_sorted = vals[order]
    ys_sorted = ys[order]
    xs_sorted = xs[order]
    bounds = np.flatnonzero(np.diff(v_sorted)) + 1
    starts = np.r_[0, bounds]
    ends = np.r_[bounds, len(v_sorted)]
    for s_idx, e_idx in zip(starts, ends):
        cid = int(v_sorted[s_idx])
        if cid not in keep:
            continue
        gy = ys_sorted[s_idx:e_idx] + y0
        gx = xs_sorted[s_idx:e_idx] + x0
        existing = canvas[gy, gx]
        if (existing > 0).mean() > 0.3:
            continue
        free = existing == 0
        canvas[gy[free], gx[free]] = next_id
        next_id += 1
    return next_id


def cellpose_streaming(
    src: wsi.TiledSource,
    model: wsi.IlluminationModel | None,
    size: float,
    prob: float,
    weights: Path,
    say=None,
    out_dir: Path | None = None,
) -> np.ndarray:
    """Потоковый Cellpose по адаптивным тайлам: читает и нормализует по одному окну за раз."""
    import torch
    from cellpose import models
    net = models.CellposeModel(gpu=torch.cuda.is_available(), pretrained_model=str(weights))
    try:
        h, w = src.shape
        eff_tile, ov = tile_overlap(size)
        if max(h, w) <= eff_tile:
            if say:
                say(0.0, "Cellpose")
            bgr = src.read_bgr(0, h, 0, w)
            rgb = model.normalize_tile(bgr, 0, h, 0, w) if model is not None else bgr[..., ::-1].copy()
            out = net.eval(rgb, diameter=size, cellprob_threshold=prob, batch_size=4)[0].astype(np.int32)
            if say:
                say(1.0, "Cellpose")
            return out

        canvas = wsi.alloc_labels(h, w, out_dir, "cellpose.dat", dtype=np.int32)
        rows = list(_tiles(h, tile=eff_tile, overlap=ov))
        cols = list(_tiles(w, tile=eff_tile, overlap=ov))
        next_id = 1
        for i, (y0, y1, ya, yb) in enumerate(rows):
            if say:
                say(i / len(rows), "Cellpose")
            for x0, x1, xa, xb in cols:
                bgr = src.read_bgr(y0, y1, x0, x1)
                rgb = model.normalize_tile(bgr, y0, y1, x0, x1) if model is not None else bgr[..., ::-1].copy()
                tile_lab = net.eval(rgb, diameter=size, cellprob_threshold=prob, batch_size=4)[0].astype(np.int32)
                next_id = _merge_tile_masks(canvas, tile_lab, y0, x0, ya, yb, xa, xb, h, w, next_id)
        if say:
            say(1.0, "Cellpose")
        return canvas
    finally:
        del net
        gc.collect()
        if torch.cuda.is_available():
            torch.cuda.empty_cache()


def cellpose(rgb: np.ndarray, size: float, prob: float, weights: Path, say=None) -> np.ndarray:
    src = wsi.TiledSource.from_array(rgb, is_rgb=True)
    return cellpose_streaming(src, None, size, prob, weights, say=say)


def _tiles(n: int, tile: int | None = None, overlap: int | None = None):
    """Участки оси: что читать и какую часть ответа взять. Все границы кратны BLOCK."""
    t = TILE if tile is None else int(tile)
    ov = OVERLAP if overlap is None else int(overlap)
    step = t - 2 * ov
    if step <= 0:
        raise ValueError(f"некорректный шаг тайла: tile={t}, overlap={ov}")
    starts = range(0, max(n - 2 * ov, 1), step)
    for k, s in enumerate(starts):
        e = min(s + t, n)
        lo, hi = 0 if k == 0 else s + ov, n if e == n else e - ov
        yield s, e, lo, hi
        if e == n:
            return


def _ort_providers(ort) -> list[str]:
    avail = set(ort.get_available_providers())
    ordered = [p for p in ("CUDAExecutionProvider", "CPUExecutionProvider") if p in avail]
    return ordered or ["CPUExecutionProvider"]


def _resize_labels_streaming(lab_s: np.ndarray, out_h: int, out_w: int, out_dir: Path | None = None, name: str = "stardist.dat") -> np.ndarray:
    """Масштабирует карту меток к (out_h, out_w) полосами без выделения промежуточного float32 на весь кадр."""
    sh, sw = lab_s.shape
    if sh == out_h and sw == out_w:
        return lab_s.astype(np.int32, copy=False)
    out = wsi.alloc_labels(out_h, out_w, out_dir, name, dtype=np.int32)
    max_id = int(lab_s.max()) if lab_s.size else 0
    if max_id == 0:
        return out
    use_u16 = max_id < 65535
    src_arr = lab_s.astype(np.uint16, copy=False) if use_u16 else lab_s.astype(np.float32, copy=False)
    for y0 in range(0, out_h, 1024):
        y1 = min(out_h, y0 + 1024)
        band = wsi.sample_map(src_arr, out_h, out_w, y0, y1, 0, out_w, linear=False)
        out[y0:y1] = band.astype(np.int32, copy=False)
    return out


def stardist_streaming(
    src: wsi.TiledSource,
    model: wsi.IlluminationModel | None,
    size: float,
    prob: float,
    weights: Path,
    say=None,
    out_dir: Path | None = None,
    sd_bounds: tuple[np.ndarray, np.ndarray] | None = None,
) -> np.ndarray:
    """Потоковый StarDist ONNX: читает, нормализует и масштабирует только по одному тайлу за раз."""
    import onnxruntime as ort
    from stardist.geometry import polygons_to_label
    from stardist.nms import non_maximum_suppression_sparse

    full_h, full_w = src.shape
    s = 20.0 / float(size)  # сеть обучена на ядрах H&E диаметром около 20 px
    hs, ws = max(1, round(full_h * s)), max(1, round(full_w * s))
    if min(hs, ws) < BLOCK:
        raise ValueError("снимок слишком мал для поиска клеток такого размера")
    hp, wp = hs + (-hs % BLOCK), ws + (-ws % BLOCK)

    if model is not None:
        sd_lo, sd_hi = model.sd_lo_rgb, model.sd_hi_rgb
    elif sd_bounds is not None:
        sd_lo, sd_hi = sd_bounds
    else:
        ov = src.overview_bgr(max_side=1024)[..., ::-1].astype(np.float32)
        sd_lo, sd_hi = np.percentile(ov, [1.0, 99.8], axis=(0, 1)).astype(np.float32)
    denom = np.maximum(sd_hi - sd_lo, 1e-6)

    opts = ort.SessionOptions()
    opts.intra_op_num_threads = max(1, min(8, (os.cpu_count() or 2) // 2))
    net = ort.InferenceSession(str(weights), opts, providers=_ort_providers(ort))

    rows, cols = list(_tiles(hp)), list(_tiles(wp))
    interp = cv2.INTER_AREA if s < 1.0 else cv2.INTER_CUBIC
    probs, dists, points = [], [], []
    for i, (y0, y1, ya, yb) in enumerate(rows):
        if say:
            say(i / len(rows), "StarDist")
        vh = min(y1, hs) - y0
        pad_b = y1 - (y0 + vh)
        sy0 = max(0, int(np.floor(y0 / s)) - 2)
        sy1 = min(full_h, max(sy0 + 1, int(np.ceil((y0 + vh) / s)) + 2))
        for x0, x1, xa, xb in cols:
            vw = min(x1, ws) - x0
            pad_r = x1 - (x0 + vw)
            sx0 = max(0, int(np.floor(x0 / s)) - 2)
            sx1 = min(full_w, max(sx0 + 1, int(np.ceil((x0 + vw) / s)) + 2))

            bgr = src.read_bgr(sy0, sy1, sx0, sx1)
            rgb_t = model.normalize_tile(bgr, sy0, sy1, sx0, sx1) if model is not None else bgr[..., ::-1]
            xt = (rgb_t.astype(np.float32) - sd_lo) / denom
            # Отображаем локальное окно источника точно в сетку масштабированного тайла [y0..y0+vh, x0..x0+vw]
            inv_s = 1.0 / s
            M = np.array(
                [
                    [inv_s, 0.0, (x0 + 0.5) * inv_s - 0.5 - sx0],
                    [0.0, inv_s, (y0 + 0.5) * inv_s - 0.5 - sy0],
                ],
                dtype=np.float64,
            )
            patch = cv2.warpAffine(xt, M, (vw, vh), flags=interp | cv2.WARP_INVERSE_MAP, borderMode=cv2.BORDER_REFLECT)
            if pad_b > 0 or pad_r > 0:
                patch = np.pad(patch, ((0, pad_b), (0, pad_r), (0, 0)), mode="reflect")

            p, d = net.run(["prob", "dist"], {"image": np.ascontiguousarray(patch[None])})
            cut = np.s_[0, (ya - y0) // 2:(yb - y0) // 2, (xa - x0) // 2:(xb - x0) // 2]
            p, d = p[cut][..., 0], np.maximum(1e-3, d[cut])
            ok = p > prob
            at = np.argwhere(ok) + [ya // 2, xa // 2]
            inner = ((at >= 2) & (at < np.array([hp, wp]) // 2 - 2)).all(1)
            probs.append(p[ok][inner])
            dists.append(d[ok][inner])
            points.append(at[inner] * 2)

    p, d, at = np.concatenate(probs), np.concatenate(dists), np.concatenate(points)
    inside = (at < [hs, ws]).all(1)
    p, d, at = p[inside], d[inside], at[inside]
    if not len(p):
        return wsi.alloc_labels(full_h, full_w, out_dir, "stardist.dat", dtype=np.int32)
    at, p, d, _ = non_maximum_suppression_sparse(d, p, at, nms_thresh=0.3)
    lab_s = polygons_to_label(d, at, prob=p, shape=(hs, ws))
    return _resize_labels_streaming(lab_s, full_h, full_w, out_dir=out_dir, name="stardist.dat")


def stardist(rgb: np.ndarray, size: float, prob: float, weights: Path, say=None, valid: np.ndarray | None = None) -> np.ndarray:
    """То же, что StarDist2D.predict_instances, но без TensorFlow: сеть в ONNX (CUDA с fallback на CPU), сборка клеток — из stardist."""
    if rgb.shape[0] * rgb.shape[1] > _STREAM_PIXELS:
        src = wsi.TiledSource.from_array(rgb, is_rgb=True)
        ov = src.overview_bgr(max_side=1024)[..., ::-1].astype(np.float32)
        if valid is not None and valid.any():
            vm = cv2.resize(valid.astype(np.uint8), (ov.shape[1], ov.shape[0]), interpolation=cv2.INTER_NEAREST) > 0
            sample = ov[vm] if vm.any() else ov.reshape(-1, 3)
        else:
            sample = ov.reshape(-1, 3)
        lo, hi = np.percentile(sample, [1.0, 99.8], axis=0).astype(np.float32)
        return stardist_streaming(src, None, size, prob, weights, say=say, sd_bounds=(lo, hi))

    import onnxruntime as ort
    from stardist.geometry import polygons_to_label
    from stardist.nms import non_maximum_suppression_sparse
    x = rgb.astype(np.float32)
    if valid is not None and valid.any():
        sample = x[valid][::max(1, int(valid.sum() // 20000))]
        lo, hi = np.percentile(sample, [1, 99.8], axis=0)
    else:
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
    net = ort.InferenceSession(str(weights), opts, providers=_ort_providers(ort))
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


def _max_label_streaming(lab: np.ndarray) -> int:
    h = lab.shape[0]
    m = 0
    for y0 in range(0, h, 1024):
        band = lab[y0:min(h, y0 + 1024)]
        if band.size:
            bm = int(band.max())
            if bm > m:
                m = bm
    return m


def combine_streaming(
    main: np.ndarray,
    extra: np.ndarray,
    src: wsi.TiledSource,
    model: wsi.IlluminationModel,
    min_dark: float,
    overlap: float,
    min_area: int,
    out_dir: Path | None = None,
    *,
    split_merged: bool = False,
    split_cover: float = 0.5,
    split_min_coverage: float = 0.45,
    return_dark: bool = False,
):
    """Потоковое объединение масок Cellpose и StarDist полосами по 1024 строки (без полного float32 dark).

    Возвращает (labels, source, centers_xy, areas) или при return_dark=True
    (labels, source, centers_xy, areas, dark_mean).
    """
    h, w = src.shape
    max_a = _max_label_streaming(main)
    max_b = _max_label_streaming(extra)

    cnt_a = np.zeros(max_a + 1, dtype=np.int64)
    sum_dark_a = np.zeros(max_a + 1, dtype=np.float64)
    cnt_b = np.zeros(max_b + 1, dtype=np.int64)
    sum_dark_b = np.zeros(max_b + 1, dtype=np.float64)

    # Проход 1: площади и средняя темнота клеток обеих сетей по полосам
    for y0 in range(0, h, 1024):
        y1 = min(h, y0 + 1024)
        dark = model.darkness_tile(src.read_bgr(y0, y1, 0, w), y0, y1, 0, w).ravel()
        ba = main[y0:y1].ravel()
        bb = extra[y0:y1].ravel()
        if max_a:
            cnt_a += np.bincount(ba, minlength=max_a + 1)
            sum_dark_a += np.bincount(ba, weights=dark, minlength=max_a + 1)
        if max_b:
            cnt_b += np.bincount(bb, minlength=max_b + 1)
            sum_dark_b += np.bincount(bb, weights=dark, minlength=max_b + 1)

    mean_dark_a = sum_dark_a / np.maximum(cnt_a, 1)
    mean_dark_b = sum_dark_b / np.maximum(cnt_b, 1)
    thresh = float(min_dark) * model.dark_scale
    keep_a = (cnt_a >= min_area) & (mean_dark_a >= thresh)
    keep_a[0] = False
    keep_b = (cnt_b >= min_area) & (mean_dark_b >= thresh)
    keep_b[0] = False

    # Проход 2: перекрытие выживших клеток extra с выжившими клетками main (и пары (b, a) при split_merged)
    overlap_b = np.zeros(max_b + 1, dtype=np.int64)
    pair_counts: dict[int, int] = {}
    stride = max_a + 1
    if keep_b.any() and keep_a.any():
        for y0 in range(0, h, 1024):
            y1 = min(h, y0 + 1024)
            ba = main[y0:y1]
            bb = extra[y0:y1]
            in_a = keep_a[ba]
            if in_a.any():
                overlap_b += np.bincount(bb[in_a], minlength=max_b + 1)
                if split_merged:
                    both = in_a & keep_b[bb]
                    if both.any():
                        keys = bb[both].astype(np.int64) * stride + ba[both].astype(np.int64)
                        uniq, cnts = np.unique(keys, return_counts=True)
                        for k_val, c_val in zip(uniq.tolist(), cnts.tolist()):
                            pair_counts[k_val] = pair_counts.get(k_val, 0) + c_val

    add_b = keep_b & ((overlap_b / np.maximum(cnt_b, 1)) < overlap)
    add_b[0] = False

    if split_merged and pair_counts:
        by_a: dict[int, list[tuple[int, int]]] = {}
        for k_val, c_val in pair_counts.items():
            bid = k_val // stride
            aid = k_val % stride
            if cnt_b[bid] > 0 and c_val / cnt_b[bid] >= split_cover:
                by_a.setdefault(aid, []).append((bid, c_val))
        for aid, members in by_a.items():
            if len(members) >= 2 and cnt_a[aid] > 0:
                cov = sum(c_val for _, c_val in members) / cnt_a[aid]
                if cov >= split_min_coverage:
                    keep_a[aid] = False
                    for bid, _ in members:
                        add_b[bid] = True

    # Финальная таблица перенумерации и сразу потоковый расчёт центров и площадей
    lut_a = np.zeros(max_a + 1, dtype=np.int32)
    n_a = int(keep_a.sum())
    if n_a:
        lut_a[keep_a] = np.arange(1, n_a + 1, dtype=np.int32)

    lut_b = np.zeros(max_b + 1, dtype=np.int32)
    n_b = int(add_b.sum())
    if n_b:
        lut_b[add_b] = np.arange(n_a + 1, n_a + n_b + 1, dtype=np.int32)

    total_est = n_a + n_b
    est_dark = np.zeros(total_est + 1, dtype=np.float32)
    if n_a:
        est_dark[1:n_a + 1] = mean_dark_a[keep_a].astype(np.float32)
    if n_b:
        est_dark[n_a + 1:total_est + 1] = mean_dark_b[add_b].astype(np.float32)

    out_dtype = np.uint16 if total_est < 65535 else np.int32
    raw_out = wsi.alloc_labels(h, w, out_dir, "combined.dat", dtype=out_dtype)

    out_cnt = np.zeros(total_est + 1, dtype=np.int64)
    out_sx = np.zeros(total_est + 1, dtype=np.float64)
    out_sy = np.zeros(total_est + 1, dtype=np.float64)
    xs_row = np.arange(w, dtype=np.float64)

    for y0 in range(0, h, 1024):
        y1 = min(h, y0 + 1024)
        ma = lut_a[main[y0:y1]]
        mb = lut_b[extra[y0:y1]]
        comb = np.where(ma > 0, ma, mb)
        raw_out[y0:y1] = comb.astype(out_dtype, copy=False)
        ys_local, xs_local = np.nonzero(comb)
        if len(ys_local):
            vals = comb[ys_local, xs_local]
            out_cnt += np.bincount(vals, minlength=total_est + 1)
            out_sx += np.bincount(vals, weights=xs_row[xs_local], minlength=total_est + 1)
            out_sy += np.bincount(vals, weights=(ys_local + y0).astype(np.float64), minlength=total_est + 1)

    # Убираем пустые ID (если клетка extra была целиком перекрыта, хотя share < overlap — страховка)
    alive = out_cnt[1:] > 0
    if not alive.all():
        compact = np.zeros(total_est + 1, dtype=np.int32)
        new_ids = np.arange(1, int(alive.sum()) + 1, dtype=np.int32)
        compact[1:][alive] = new_ids
        for y0 in range(0, h, 1024):
            y1 = min(h, y0 + 1024)
            raw_out[y0:y1] = compact[raw_out[y0:y1]].astype(out_dtype, copy=False)
        kept_idx = np.flatnonzero(alive) + 1
    else:
        kept_idx = np.arange(1, total_est + 1, dtype=np.int64)

    areas = out_cnt[kept_idx]
    centers = np.c_[out_sx[kept_idx] / np.maximum(areas, 1), out_sy[kept_idx] / np.maximum(areas, 1)] if len(kept_idx) else np.zeros((0, 2), float)
    source = (kept_idx > n_a).astype(int)
    if return_dark:
        return raw_out, source, centers, areas, est_dark[kept_idx]
    return raw_out, source, centers, areas


def _preview_streaming(src: wsi.TiledSource, lab: np.ndarray, out_path: Path, max_side: int = 2400) -> None:
    """Строит превью cells.jpg на уменьшенном обзоре без копирования полного снимка."""
    view = src.overview_bgr(max_side=max_side).copy()
    oh, ow = view.shape[:2]
    h, w = src.shape
    ys = np.clip(np.round((np.arange(oh) + 0.5) * h / oh - 0.5).astype(int), 0, h - 1)
    xs = np.clip(np.round((np.arange(ow) + 0.5) * w / ow - 0.5).astype(int), 0, w - 1)
    small_lab = np.empty((oh, ow), dtype=np.int32)
    for oy, sy in enumerate(ys):
        small_lab[oy] = lab[sy, xs]
    edge = (small_lab != np.roll(small_lab, 1, 0)) | (small_lab != np.roll(small_lab, 1, 1))
    view[cv2.dilate(edge.astype(np.uint8), np.ones((3, 3), np.uint8)) > 0] = (0, 200, 255)
    io.imwrite(out_path, view)


def segment_file(image: Path, out: Path, params: dict, say) -> dict:
    """Находит клетки и пишет cells.npz: labels — номер клетки в каждом пикселе, source — какая сеть её нашла."""
    if gone := missing():
        raise RuntimeError(f"не установлены пакеты: {', '.join(gone)}. Нужна установка spinalatlas[worker]")
    say(0.01, "Проверка весов")
    weights = {n: find_model(n, say) for n in ("cellpose", "stardist")}
    cp_size, sd_size, min_area = resolve_sizes(params)
    with wsi.TiledSource(image) as src, tempfile.TemporaryDirectory(prefix="sa_nets_", ignore_cleanup_errors=True) as work_dir:
        scratch = Path(work_dir)
        a = b = lab = None
        try:
            model = wsi.IlluminationModel.from_source(src)
            say(0.15, "Cellpose")
            a = cellpose_streaming(
                src, model, cp_size, params["cellpose_prob"], weights["cellpose"],
                lambda f, _: say(0.15 + 0.55 * f, "Cellpose"),
                out_dir=scratch,
            )
            say(0.7, "StarDist")
            b = stardist_streaming(
                src, model, sd_size, params["stardist_prob"], weights["stardist"],
                lambda f, _: say(0.7 + 0.2 * f, "StarDist"),
                out_dir=scratch,
            )
            say(0.92, "Объединение клеток")
            lab, source, centers, area, dark_mean = combine_streaming(
                a, b, src, model, params["min_dark"], params["overlap"], min_area, out_dir=scratch,
                split_merged=bool(params.get("split_merged", False)),
                return_dark=True,
            )
            wsi.close_memmap(a)
            wsi.close_memmap(b)
            a = b = None
            gc.collect()
            if len(area) == 0:
                raise RuntimeError("не найдено ни одной клетки: проверьте размер клетки и окраску снимка")
            np.savez_compressed(
                out / "cells.npz",
                labels=lab,
                source=source,
                dark_mean=dark_mean.astype(np.float32),
                dark_scale=np.float32(model.dark_scale),
            )
            with open(out / "cells.csv", "w", encoding="utf-8-sig", newline="") as f:
                f.write("id,x_px,y_px,area_px,source\n")
                f.writelines(
                    f"{i + 1},{c[0]:.1f},{c[1]:.1f},{int(s)},{('cellpose', 'stardist')[k]}\n"
                    for i, (c, s, k) in enumerate(zip(centers, area, source))
                )
            _preview_streaming(src, lab, out / "cells.jpg")
            say(1.0, "Готово")
            print(f"клеток: {len(area)}, из них добавил StarDist: {int(source.sum())}")
            return {
                "cells": int(len(area)),
                "from_stardist": int(source.sum()),
                "median_area_px": float(np.median(area)),
                "preview": "cells.jpg",
            }
        finally:
            for arr in (a, b, lab):
                wsi.close_memmap(arr)
            a = b = lab = None
            gc.collect()
