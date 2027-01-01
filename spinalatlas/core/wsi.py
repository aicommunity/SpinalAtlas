"""Потоковое чтение и оконная предобработка крупных снимков (WSI / панорам > 4096 px).

Позволяет обрабатывать панорамы 20 000 × 20 000 px (< 2 ГБ ОЗУ) без загрузки всего кадра
в float32: для тайловых/пирамидальных TIFF декодируются только пересекающие окно тайлы,
а для плоских PNG/JPEG свыше порога используется временный дисковый memmap.
"""
from __future__ import annotations

import gc
import tempfile
from collections import OrderedDict
from pathlib import Path

import cv2
import numpy as np

from . import io
from .paths import resolve

# Выше 64 Мпикс (~192 МБ uint8) не-тайловые снимки выгружаются в дисковый memmap,
# чтобы не держать исходный кадр в ОЗУ во время работы нейросетей.
MEMMAP_PIXELS = 64_000_000
_TILE_CACHE_LIMIT = 64


def close_memmap(arr) -> None:
    """Явно закрывает отображение np.memmap (критично для удаления временных файлов на Windows)."""
    if isinstance(arr, np.memmap):
        mm = getattr(arr, "_mmap", None)
        if mm is not None:
            try:
                mm.close()
            except OSError:
                pass


def _to_bgr_uint8(arr: np.ndarray, is_rgb: bool = True) -> np.ndarray:
    """Приводит 2D/3D/4-канальный тайл к uint8 BGR."""
    if arr.dtype != np.uint8:
        if arr.dtype == np.uint16:
            arr = (arr >> 8).astype(np.uint8)
        else:
            arr = np.clip(arr, 0, 255).astype(np.uint8)
    if arr.ndim == 2:
        return cv2.cvtColor(arr, cv2.COLOR_GRAY2BGR)
    if arr.shape[2] == 1:
        return cv2.cvtColor(arr[..., 0], cv2.COLOR_GRAY2BGR)
    if arr.shape[2] >= 4:
        arr = arr[..., :3]
    return arr[..., ::-1].copy() if is_rgb else np.ascontiguousarray(arr)


def sample_map(low: np.ndarray, full_h: int, full_w: int, y0: int, y1: int, x0: int, x1: int, *, linear: bool = True) -> np.ndarray:
    """Интерполирует низкоразрешающую карту (H_low, W_low[, C]) точно на окно [y0:y1, x0:x1] полного снимка.

    Геометрия пиксельных центров совпадает с cv2.resize(low, (full_w, full_h)), без выделения полного кадра.
    """
    lh, lw = low.shape[:2]
    th, tw = y1 - y0, x1 - x0
    if th <= 0 or tw <= 0:
        shape = (max(0, th), max(0, tw), *low.shape[2:])
        return np.empty(shape, dtype=low.dtype)
    sx = lw / max(full_w, 1)
    sy = lh / max(full_h, 1)
    M = np.array(
        [[sx, 0.0, (x0 + 0.5) * sx - 0.5], [0.0, sy, (y0 + 0.5) * sy - 0.5]],
        dtype=np.float64,
    )
    interp = cv2.INTER_LINEAR if linear else cv2.INTER_NEAREST
    src = low.astype(np.uint8) if low.dtype == bool else low
    out = cv2.warpAffine(
        src,
        M,
        (tw, th),
        flags=interp | cv2.WARP_INVERSE_MAP,
        borderMode=cv2.BORDER_REPLICATE,
    )
    return out > 0 if low.dtype == bool else out


class TiledSource:
    """Потоковый источник пикселей BGR: читает только нужное окно [y0:y1, x0:x1]."""

    def __init__(self, path: str | Path | None = None, *, array: np.ndarray | None = None, is_rgb: bool = False):
        self._tf = None
        self._page = None
        self._arr: np.ndarray | None = None
        self._is_rgb = is_rgb
        self._tmp: tempfile.TemporaryDirectory | None = None
        self._tile_cache: OrderedDict[int, np.ndarray] = OrderedDict()
        self._tiled_tiff = False
        self._tiff_rgb = True
        self.height = 0
        self.width = 0

        if array is not None:
            self._arr = array
            self.height, self.width = int(array.shape[0]), int(array.shape[1])
            return

        if path is None:
            raise ValueError("нужно указать path или array")
        p = resolve(path)
        if p.suffix.lower() in (".tif", ".tiff") and self._try_open_tiled_tiff(p):
            return

        # Плоский файл (PNG/JPEG/BMP или не-тайловый TIFF)
        img = self._read_flat(p)
        self.height, self.width = int(img.shape[0]), int(img.shape[1])
        if self.height * self.width > MEMMAP_PIXELS:
            self._tmp = tempfile.TemporaryDirectory(prefix="sa_wsi_")
            mm_path = Path(self._tmp.name) / "src.dat"
            mm = np.memmap(mm_path, dtype=np.uint8, mode="w+", shape=(self.height, self.width, 3))
            # Копируем полосами, чтобы не удваивать пик памяти
            for y0 in range(0, self.height, 1024):
                y1 = min(self.height, y0 + 1024)
                mm[y0:y1] = img[y0:y1]
            mm.flush()
            self._arr = mm
            del img
            gc.collect()
        else:
            self._arr = img

    @classmethod
    def from_array(cls, arr: np.ndarray, *, is_rgb: bool = False) -> "TiledSource":
        return cls(array=arr, is_rgb=is_rgb)

    @property
    def shape(self) -> tuple[int, int]:
        return (self.height, self.width)

    @property
    def is_tiled_tiff(self) -> bool:
        return self._tiled_tiff

    def _read_flat(self, p: Path) -> np.ndarray:
        try:
            return io.imread(p)
        except Exception:
            if p.suffix.lower() in (".tif", ".tiff"):
                import tifffile
                arr = tifffile.imread(p)
                if arr.ndim == 3 and arr.shape[0] in (1, 3, 4) and arr.shape[2] not in (1, 3, 4):
                    arr = np.moveaxis(arr, 0, -1)
                return _to_bgr_uint8(arr, is_rgb=True)
            raise

    def _try_open_tiled_tiff(self, p: Path) -> bool:
        tf = None
        try:
            import tifffile
            tf = tifffile.TiffFile(p)
            page = tf.series[0].pages[0] if tf.series else tf.pages[0]
            # Поддерживаем потоковое декодирование только для 2D/3D chunky (MINISBLACK/RGB) и доступного кодека
            ok_shape = page.ndim == 2 or (page.ndim == 3 and page.shape[2] in (1, 3, 4))
            raw_planar = getattr(page, "planarconfig", None)
            planar = 1 if raw_planar is None else int(raw_planar)
            raw_photo = getattr(page, "photometric", None)
            photo = 2 if raw_photo is None else int(raw_photo)
            raw_tdepth = getattr(page, "tiledepth", None)
            tdepth = 1 if raw_tdepth is None else int(raw_tdepth)
            offsets = getattr(page, "dataoffsets", None) or ()
            if not (page.is_tiled and ok_shape and planar == 1 and photo in (1, 2) and tdepth == 1
                    and len(offsets) > 0 and page.dtype in (np.uint8, np.uint16)):
                tf.close()
                return False
            self._tf = tf
            self._page = page
            self.height, self.width = int(page.shape[0]), int(page.shape[1])
            self._tiled_tiff = True
            self._tiff_rgb = True
            # Пробное декодирование первого непустого тайла: при отсутствии кодека (например LZW/JPEG без imagecodecs) откатываемся на _read_flat
            probe_idx = next((idx for idx, cnt in enumerate(page.databytecounts) if int(cnt) > 0), 0)
            self._decode_tiff_tile(probe_idx)
            return True
        except Exception:
            self._tile_cache.clear()
            self._tiled_tiff = False
            self._page = None
            if tf is not None:
                try:
                    tf.close()
                except OSError:
                    pass
            self._tf = None
            return False

    def _decode_tiff_tile(self, index: int) -> np.ndarray:
        cached = self._tile_cache.get(index)
        if cached is not None:
            self._tile_cache.move_to_end(index)
            return cached
        page = self._page
        assert page is not None and self._tf is not None
        offset = int(page.dataoffsets[index])
        count = int(page.databytecounts[index])
        th, tw = int(page.tilelength), int(page.tilewidth)
        if count <= 0:
            tile = np.zeros((th, tw, 3), dtype=np.uint8)
        else:
            fh = self._tf.filehandle
            fh.seek(offset)
            raw = fh.read(count)
            jtables = getattr(page, "jpegtables", None)
            if jtables is not None:
                seg, _, _ = page.decode(raw, index, jpegtables=jtables)
            else:
                seg, _, _ = page.decode(raw, index)
            arr = seg[0]
            if arr.ndim == 3 and arr.shape[-1] == 1:
                arr = arr[..., 0]
            tile = _to_bgr_uint8(arr, is_rgb=self._tiff_rgb)
        self._tile_cache[index] = tile
        if len(self._tile_cache) > _TILE_CACHE_LIMIT:
            self._tile_cache.popitem(last=False)
        return tile

    def read_bgr(self, y0: int, y1: int, x0: int, x1: int) -> np.ndarray:
        """Читает окно [y0:y1, x0:x1] в формате uint8 BGR."""
        y0 = max(0, min(self.height, int(y0)))
        y1 = max(y0, min(self.height, int(y1)))
        x0 = max(0, min(self.width, int(x0)))
        x1 = max(x0, min(self.width, int(x1)))
        if y1 <= y0 or x1 <= x0:
            return np.zeros((0, 0, 3), dtype=np.uint8)

        if self._tiled_tiff:
            page = self._page
            assert page is not None
            th, tw = int(page.tilelength), int(page.tilewidth)
            cols = (self.width + tw - 1) // tw
            out = np.empty((y1 - y0, x1 - x0, 3), dtype=np.uint8)
            ty0, ty1 = y0 // th, (y1 - 1) // th
            tx0, tx1 = x0 // tw, (x1 - 1) // tw
            for ty in range(ty0, ty1 + 1):
                py0 = ty * th
                for tx in range(tx0, tx1 + 1):
                    px0 = tx * tw
                    tile = self._decode_tiff_tile(ty * cols + tx)
                    sy0, sy1 = max(y0, py0), min(y1, py0 + th)
                    sx0, sx1 = max(x0, px0), min(x1, px0 + tw)
                    out[sy0 - y0:sy1 - y0, sx0 - x0:sx1 - x0] = tile[sy0 - py0:sy1 - py0, sx0 - px0:sx1 - px0]
            return out

        assert self._arr is not None
        patch = self._arr[y0:y1, x0:x1]
        if isinstance(self._arr, np.memmap):
            patch = np.array(patch, copy=True)
        return _to_bgr_uint8(patch, is_rgb=self._is_rgb)

    def overview_bgr(self, max_side: int = 1024) -> np.ndarray:
        """Возвращает уменьшенный обзор снимка (max(h, w) <= max_side) без загрузки полного кадра в RAM."""
        scale = min(1.0, max_side / max(self.height, self.width, 1))
        ow, oh = max(8, round(self.width * scale)), max(8, round(self.height * scale))

        # 1. Пирамидальный TIFF: если есть готовый уровень >= max_side, читаем сразу его
        if self._tiled_tiff and self._tf is not None and self._tf.series:
            levels = getattr(self._tf.series[0], "levels", None) or []
            best = None
            for lvl in levels[1:]:
                lshape = lvl.shape
                ok_lvl = len(lshape) == 2 or (len(lshape) == 3 and lshape[2] in (1, 3, 4))
                if ok_lvl and max(lshape[0], lshape[1]) >= max_side:
                    if best is None or max(lshape[0], lshape[1]) < max(best.shape[0], best.shape[1]):
                        best = lvl
            if best is not None:
                try:
                    arr = _to_bgr_uint8(best.asarray(), is_rgb=self._tiff_rgb)
                    return cv2.resize(arr, (ow, oh), interpolation=cv2.INTER_AREA)
                except Exception:
                    pass

        # 2. Небольшой снимок в памяти
        if not self._tiled_tiff and self._arr is not None and self.height * self.width <= MEMMAP_PIXELS:
            small = cv2.resize(self._arr, (ow, oh), interpolation=cv2.INTER_AREA)
            return _to_bgr_uint8(small, is_rgb=self._is_rgb)

        # 3. Крупный тайловый TIFF или memmap: собираем обзор полосами с INTER_AREA
        out = np.empty((oh, ow, 3), dtype=np.uint8)
        band_out = max(16, min(oh, 128))
        for oy0 in range(0, oh, band_out):
            oy1 = min(oh, oy0 + band_out)
            sy0 = int(np.floor(oy0 * self.height / oh))
            sy1 = min(self.height, max(sy0 + 1, int(np.ceil(oy1 * self.height / oh))))
            if self._tiled_tiff:
                # Читаем полосу кусками по ширине, чтобы не выделять широкую строку на 50k px
                strip = np.empty((oy1 - oy0, ow, 3), dtype=np.uint8)
                band_x = max(16, min(ow, 256))
                for ox0 in range(0, ow, band_x):
                    ox1 = min(ow, ox0 + band_x)
                    sx0 = int(np.floor(ox0 * self.width / ow))
                    sx1 = min(self.width, max(sx0 + 1, int(np.ceil(ox1 * self.width / ow))))
                    patch = self.read_bgr(sy0, sy1, sx0, sx1)
                    strip[:, ox0:ox1] = cv2.resize(patch, (ox1 - ox0, oy1 - oy0), interpolation=cv2.INTER_AREA)
                out[oy0:oy1] = strip
            else:
                patch = self.read_bgr(sy0, sy1, 0, self.width)
                out[oy0:oy1] = cv2.resize(patch, (ow, oy1 - oy0), interpolation=cv2.INTER_AREA)
        return out

    def close(self) -> None:
        self._tile_cache.clear()
        if self._tf is not None:
            try:
                self._tf.close()
            except OSError:
                pass
            self._tf = None
            self._page = None
        if isinstance(self._arr, np.memmap):
            close_memmap(self._arr)
        self._arr = None
        if self._tmp is not None:
            gc.collect()
            try:
                self._tmp.cleanup()
            except OSError:
                pass
            self._tmp = None

    def __enter__(self) -> "TiledSource":
        return self

    def __exit__(self, *_exc) -> None:
        self.close()


class IlluminationModel:
    """Низкоразрешающая модель освещённости, полей склейки и локального контраста для потокового тайлинга.

    Рассчитывается один раз на обзоре (<= 1024 px, < 5 МБ ОЗУ) и применяется к каждому тайлу отдельно.
    """

    def __init__(
        self,
        full_h: int,
        full_w: int,
        margin_low: np.ndarray,
        fill_bgr: np.ndarray,
        bg_small_rgb: np.ndarray,
        ref_bg_rgb: np.ndarray,
        lo_rgb: np.ndarray,
        hi_rgb: np.ndarray,
        sd_lo_rgb: np.ndarray,
        sd_hi_rgb: np.ndarray,
        dark_bg_small: np.ndarray,
        dark_scale: float,
    ):
        self.full_h = full_h
        self.full_w = full_w
        self.margin_low = margin_low
        self.fill_bgr = fill_bgr
        self.bg_small_rgb = bg_small_rgb
        self.ref_bg_rgb = ref_bg_rgb
        self.lo_rgb = lo_rgb
        self.hi_rgb = hi_rgb
        self.sd_lo_rgb = sd_lo_rgb
        self.sd_hi_rgb = sd_hi_rgb
        self.dark_bg_small = dark_bg_small
        self.dark_scale = float(dark_scale)

    @classmethod
    def from_source(
        cls,
        src: TiledSource,
        *,
        valid_low: np.ndarray | None = None,
        fill_margins_enabled: bool = True,
    ) -> "IlluminationModel":
        full_h, full_w = src.shape
        overview = src.overview_bgr(max_side=1024)
        oh, ow = overview.shape[:2]
        scale_ov = oh / max(full_h, 1)

        if fill_margins_enabled:
            empty = ((overview.max(2) <= 12) | (overview.min(2) >= 250)).astype(np.uint8)
            n_cc, lab_cc, st_cc, _ = cv2.connectedComponentsWithStats(empty)
            big = np.isin(lab_cc, [i for i in range(1, n_cc) if st_cc[i, 4] > 2e-3 * empty.size])
            dk = max(3, int(round(9 * scale_ov)) | 1)
            margin_low = cv2.dilate(big.astype(np.uint8), np.ones((dk, dk), np.uint8)) > 0
            if (~margin_low).any():
                fill_bgr = np.median(overview[~margin_low][::max(1, int((~margin_low).sum() // 5000))], axis=0).astype(np.uint8)
            else:
                fill_bgr = np.array([220, 220, 220], dtype=np.uint8)
        else:
            margin_low = np.zeros((oh, ow), dtype=bool)
            fill_bgr = np.array([220, 220, 220], dtype=np.uint8)

        if valid_low is None:
            em = max(1, int(round(40 * scale_ov)))
            ok_pad = cv2.copyMakeBorder((~margin_low).astype(np.uint8), 1, 1, 1, 1, cv2.BORDER_CONSTANT, value=0)
            valid_ov = cv2.erode(ok_pad, np.ones((2 * em + 1, 2 * em + 1), np.uint8))[1:-1, 1:-1] > 0
            if not valid_ov.any():
                valid_ov = ~margin_low if (~margin_low).any() else np.ones((oh, ow), dtype=bool)
        else:
            valid_ov = cv2.resize(valid_low.astype(np.uint8), (ow, oh), interpolation=cv2.INTER_NEAREST) > 0
            if not valid_ov.any():
                valid_ov = np.ones((oh, ow), dtype=bool)

        filled = overview.copy()
        if margin_low.any():
            filled[margin_low] = fill_bgr
        rgb_ov = filled[..., ::-1].astype(np.float32)

        # Нормированная свёртка фона на сетке <= 256 px (совпадает с normalize_local)
        f_bg = min(1.0, 256.0 / max(oh, ow, 1))
        sw, sh = max(8, round(ow * f_bg)), max(8, round(oh * f_bg))
        small = cv2.resize(rgb_ov, (sw, sh), interpolation=cv2.INTER_AREA)
        m_small = cv2.resize(valid_ov.astype(np.float32), (sw, sh), interpolation=cv2.INTER_AREA) > 0.5
        if not m_small.any():
            m_small = np.ones((sh, sw), dtype=bool)
        k = max(9, (min(sh, sw) // 10) | 1)
        ker = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (k, k))
        sigma = max(3.0, k / 2.0)
        w_blur = np.maximum(cv2.GaussianBlur(m_small.astype(np.float32), (0, 0), sigma), 1e-4)
        ch_bg = []
        for c in range(3):
            ch = small[..., c]
            closed = cv2.morphologyEx(np.where(m_small, ch, 0.0), cv2.MORPH_CLOSE, ker)
            ch_bg.append(cv2.GaussianBlur(np.where(m_small, closed, 0.0), (0, 0), sigma) / w_blur)
        bg_small_rgb = np.stack(ch_bg, axis=-1).astype(np.float32)

        bg_ov = cv2.resize(bg_small_rgb, (ow, oh), interpolation=cv2.INTER_CUBIC)
        ref_bg_rgb = np.median(bg_ov[valid_ov][::max(1, int(valid_ov.sum() // 5000))], axis=0).astype(np.float32)
        flat_ov = rgb_ov * (ref_bg_rgb / np.maximum(bg_ov, 15.0))
        sample = flat_ov[valid_ov][::max(1, int(valid_ov.sum() // 20000))]
        lo_rgb, hi_rgb = np.percentile(sample, [1.0, 99.0], axis=0).astype(np.float32)

        norm_ov = np.clip((flat_ov - lo_rgb) / np.maximum(hi_rgb - lo_rgb, 1.0) * 255.0, 0.0, 255.0)
        sd_sample = norm_ov[valid_ov][::max(1, int(valid_ov.sum() // 20000))]
        sd_lo_rgb, sd_hi_rgb = np.percentile(sd_sample, [1.0, 99.8], axis=0).astype(np.float32)

        # Фон для darkness/contrast (совпадает с neurons.darkness на ~0.1 масштабе)
        g_ov = cv2.cvtColor(overview, cv2.COLOR_BGR2GRAY)
        f_dk = min(1.0, max(8, round(full_w * 0.1)) / max(ow, 1))
        dk_w = max(8, min(ow, round(ow * f_dk)))
        dk_h = max(8, min(oh, round(oh * f_dk)))
        s_dk = cv2.resize(g_ov, (dk_w, dk_h), interpolation=cv2.INTER_AREA)
        s_dk = cv2.copyMakeBorder(s_dk, 15, 15, 15, 15, cv2.BORDER_REFLECT)
        bg_dk = cv2.morphologyEx(cv2.medianBlur(s_dk, 3), cv2.MORPH_CLOSE, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (15, 15)))
        dark_bg_small = cv2.GaussianBlur(bg_dk.astype(np.float32), (0, 0), 6)[15:-15, 15:-15].astype(np.float32)

        dark_ov = cv2.resize(dark_bg_small, (ow, oh), interpolation=cv2.INTER_CUBIC) - g_ov.astype(np.float32)
        raw_dark_scale = float(np.percentile(dark_ov[valid_ov], 99.5))
        dark_scale = 0.0 if raw_dark_scale < 1e-3 else raw_dark_scale

        return cls(
            full_h=full_h,
            full_w=full_w,
            margin_low=margin_low,
            fill_bgr=fill_bgr,
            bg_small_rgb=bg_small_rgb,
            ref_bg_rgb=ref_bg_rgb,
            lo_rgb=lo_rgb,
            hi_rgb=hi_rgb,
            sd_lo_rgb=sd_lo_rgb,
            sd_hi_rgb=sd_hi_rgb,
            dark_bg_small=dark_bg_small,
            dark_scale=dark_scale,
        )

    def normalize_tile(self, bgr_tile: np.ndarray, y0: int, y1: int, x0: int, x1: int) -> np.ndarray:
        """Заполняет поля склейки и нормализует локальную освещённость только для окна [y0:y1, x0:x1] -> uint8 RGB."""
        patch = bgr_tile
        if self.margin_low.any():
            m_tile = sample_map(self.margin_low, self.full_h, self.full_w, y0, y1, x0, x1, linear=False)
            if m_tile.any():
                patch = bgr_tile.copy()
                patch[m_tile] = self.fill_bgr
        rgb = patch[..., ::-1].astype(np.float32)
        bg = sample_map(self.bg_small_rgb, self.full_h, self.full_w, y0, y1, x0, x1, linear=True)
        flat = rgb * (self.ref_bg_rgb / np.maximum(bg, 15.0))
        norm = (flat - self.lo_rgb) / np.maximum(self.hi_rgb - self.lo_rgb, 1.0)
        return np.clip(norm * 255.0, 0.0, 255.0).astype(np.uint8)

    def darkness_tile(self, bgr_tile: np.ndarray, y0: int, y1: int, x0: int, x1: int) -> np.ndarray:
        """Вычисляет локальную темноту (bg - gray) только для окна [y0:y1, x0:x1] -> float32."""
        g = cv2.cvtColor(bgr_tile, cv2.COLOR_BGR2GRAY).astype(np.float32)
        bg = sample_map(self.dark_bg_small, self.full_h, self.full_w, y0, y1, x0, x1, linear=True)
        return bg - g


def alloc_labels(height: int, width: int, out_dir: Path | None = None, name: str = "labels.dat", dtype=np.int32) -> np.ndarray:
    """Создаёт массив масок: в памяти для обычных снимков и через memmap для WSI (> 64 Мпикс)."""
    if out_dir is not None and height * width > MEMMAP_PIXELS:
        out_dir.mkdir(parents=True, exist_ok=True)
        mm = np.memmap(out_dir / name, dtype=dtype, mode="w+", shape=(height, width))
        for y0 in range(0, height, 1024):
            mm[y0:min(height, y0 + 1024)] = 0
        return mm
    return np.zeros((height, width), dtype=dtype)
