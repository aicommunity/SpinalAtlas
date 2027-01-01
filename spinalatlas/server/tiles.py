"""Пирамидальные тайлы 512×512 для крупных снимков (WSI > 4096 px) с кэшем на диске и single-flight."""
from __future__ import annotations

import math
import os
import threading
import time
import uuid
from collections import OrderedDict
from pathlib import Path

import cv2
import numpy as np

from ..core import io
from .sections import SectionError, Sections

TILE_SIZE = 512
TILE_THRESHOLD = 4096
_MEM_CACHE_MAX = 2  # держим в ОЗУ до 2 последних повёрнутых изображений для мгновенной нарезки соседних тайлов


def pyramid_spec(width: int, height: int, tile_size: int = TILE_SIZE) -> dict:
    """Геометрия уровней пирамиды от z=0 (весь снимок в одном тайле) до max_level (1:1)."""
    long_side = max(width, height, 1)
    max_level = max(0, int(math.ceil(math.log2(max(1.0, long_side / tile_size)))))
    levels = []
    for z in range(max_level + 1):
        scale = 2.0 ** (z - max_level)
        lw = max(1, int(round(width * scale)))
        lh = max(1, int(round(height * scale)))
        levels.append({
            "z": z,
            "width": lw,
            "height": lh,
            "cols": max(1, int(math.ceil(lw / tile_size))),
            "rows": max(1, int(math.ceil(lh / tile_size))),
            "scale": scale,
        })
    return {
        "width": int(width),
        "height": int(height),
        "tile_size": tile_size,
        "max_level": max_level,
        "tiled": long_side > TILE_THRESHOLD,
        "levels": levels,
    }


def _try_tiff_level(path: Path, want_w: int, want_h: int, turns: int) -> np.ndarray | None:
    """Если снимок — пирамидальный TIFF и установлен tifffile, читает ближайший подходящий слой без полной распаковки."""
    if path.suffix.lower() not in (".tif", ".tiff"):
        return None
    try:
        import tifffile
    except ImportError:
        return None
    try:
        with tifffile.TiffFile(str(path)) as tf:
            series = tf.series[0] if tf.series else None
            pages = list(series.levels) if series is not None and getattr(series, "levels", None) else []
            if len(pages) < 2:
                return None
            # Выбираем самый маленький слой, который >= требуемого размера
            best = None
            for lvl in pages:
                sh = lvl.shape
                if len(sh) < 2:
                    continue
                lh, lw = int(sh[0]), int(sh[1])
                rw, rh = (lh, lw) if turns % 2 else (lw, lh)
                if rw >= want_w and rh >= want_h:
                    if best is None or (rw * rh) < best[0]:
                        best = (rw * rh, lvl)
            if best is None:
                return None
            arr = best[1].asarray()
            if arr.ndim == 2:
                arr = cv2.cvtColor(arr, cv2.COLOR_GRAY2BGR)
            elif arr.ndim == 3 and arr.shape[2] >= 3:
                arr = cv2.cvtColor(arr[..., :3], cv2.COLOR_RGB2BGR)
            if arr.dtype != np.uint8:
                hi = float(np.percentile(arr, 99.5)) or 1.0
                arr = np.clip(arr.astype(np.float32) * (255.0 / hi), 0, 255).astype(np.uint8)
            if turns % 4:
                arr = np.ascontiguousarray(np.rot90(arr, turns % 4))
            return arr
    except Exception:
        return None


class Tiles:
    def __init__(self, sections: Sections):
        self.sections = sections
        self._mem_lock = threading.Lock()
        self._mem_cache: OrderedDict[tuple[str, str, int], np.ndarray] = OrderedDict()

    def info(self, sid: str, turns: int = 0) -> dict:
        d = self.sections.get(sid)
        t = turns % 4
        w, h = (d["height"], d["width"]) if t % 2 else (d["width"], d["height"])
        return {**pyramid_spec(w, h, TILE_SIZE), "turns": t, "sha": d["sha256"][:12]}

    def _source_image(self, d: dict, turns: int) -> np.ndarray:
        key = (d["id"], d["sha256"][:12], turns)
        with self._mem_lock:
            if key in self._mem_cache:
                self._mem_cache.move_to_end(key)
                return self._mem_cache[key]
        img = io.imread(self.sections.ws / d["image"])
        if turns:
            img = np.ascontiguousarray(np.rot90(img, turns))
        with self._mem_lock:
            self._mem_cache[key] = img
            self._mem_cache.move_to_end(key)
            while len(self._mem_cache) > _MEM_CACHE_MAX:
                self._mem_cache.popitem(last=False)
        return img

    def tile(self, sid: str, z: int, x: int, y: int, turns: int = 0) -> Path:
        d = self.sections.get(sid)
        t = turns % 4
        w, h = (d["height"], d["width"]) if t % 2 else (d["width"], d["height"])
        spec = pyramid_spec(w, h, TILE_SIZE)
        if z < 0 or z > spec["max_level"]:
            raise SectionError("нет такого уровня приближения", 404)
        lvl = spec["levels"][z]
        if x < 0 or x >= lvl["cols"] or y < 0 or y >= lvl["rows"]:
            raise SectionError("тайл выходит за пределы снимка", 404)

        out = self.sections.thumbs / sid / "tiles" / f"{d['sha256'][:12]}-t{t}" / str(z) / f"{x}_{y}.jpg"
        if out.exists():
            try:
                if time.time() - out.stat().st_mtime > 60:
                    os.utime(out, None)
            except OSError:
                pass
            return out

        with self.sections._thumb_lock(str(out)):
            if not out.exists():
                lw, lh = lvl["width"], lvl["height"]
                x0, y0 = x * TILE_SIZE, y * TILE_SIZE
                x1, y1 = min(lw, x0 + TILE_SIZE), min(lh, y0 + TILE_SIZE)

                # Сначала пробуем прочитать слой пирамидального TIFF напрямую, иначе берём кэшированный исходник.
                src = _try_tiff_level(self.sections.ws / d["image"], lw, lh, t)
                if src is None:
                    src = self._source_image(d, t)
                sh, sw = src.shape[:2]
                if sw == lw and sh == lh:
                    patch = src[y0:y1, x0:x1]
                else:
                    # Вырезаем соответствующий прямоугольник из исходника и масштабируем только этот тайл (быстро и экономит ОЗУ).
                    sx0 = max(0, int(math.floor(x0 * sw / lw)))
                    sy0 = max(0, int(math.floor(y0 * sh / lh)))
                    sx1 = min(sw, max(sx0 + 1, int(math.ceil(x1 * sw / lw))))
                    sy1 = min(sh, max(sy0 + 1, int(math.ceil(y1 * sh / lh))))
                    crop = src[sy0:sy1, sx0:sx1]
                    patch = cv2.resize(crop, (max(1, x1 - x0), max(1, y1 - y0)), interpolation=cv2.INTER_AREA)

                out.parent.mkdir(parents=True, exist_ok=True)
                tmp = out.with_name(f"{uuid.uuid4().hex}.jpg")
                io.imwrite(tmp, np.ascontiguousarray(patch))
                os.replace(tmp, out)
                self.sections._evict_thumbs(keep=out)
        return out
