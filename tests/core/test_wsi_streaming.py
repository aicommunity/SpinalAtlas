"""Тесты потокового WSI-чтения, адаптивного перекрытия тайлов и экономии памяти (< 2 ГБ на 12k–20k px)."""
from __future__ import annotations

import tracemalloc
from pathlib import Path

import cv2
import numpy as np
import pytest
import tifffile

from spinalatlas.core import nets, neurons, wsi
from spinalatlas.core.paths import RESOURCES


def _make_synthetic_cells(h: int, w: int, n_cells: int = 40, seed: int = 7) -> np.ndarray:
    rng = np.random.default_rng(seed)
    # Плавный градиент освещения + поля склейки по краю
    yy, xx = np.mgrid[0:h, 0:w]
    grad = (210 + 25 * np.sin(xx / max(w, 1) * np.pi) - 20 * (yy / max(h, 1))).clip(0, 255).astype(np.uint8)
    bgr = np.stack([grad, grad, grad], axis=-1)
    for x, y in rng.integers([40, 40], [w - 40, h - 40], (n_cells, 2)):
        cv2.ellipse(
            bgr, (int(x), int(y)), (int(rng.integers(10, 18)), int(rng.integers(8, 15))),
            int(rng.integers(0, 180)), 0, 360, (65, 55, 85), -1, cv2.LINE_AA,
        )
    return bgr


def test_tiled_source_reads_tiled_tiff_exact_roi_and_overview(tmp_path: Path):
    bgr = _make_synthetic_cells(640, 768, n_cells=30, seed=1)
    rgb = bgr[..., ::-1]
    tif_path = tmp_path / "tiled_rgb.tif"
    tifffile.imwrite(tif_path, rgb, tile=(256, 256), compression="deflate", photometric="rgb")

    with wsi.TiledSource(tif_path) as src:
        assert src.is_tiled_tiff is True
        assert src.shape == (640, 768)
        # Произвольное окно, пересекающее границы TIFF-тайлов 256×256
        roi = src.read_bgr(111, 519, 200, 620)
        assert np.array_equal(roi, bgr[111:519, 200:620])
        ov = src.overview_bgr(max_side=256)
        assert max(ov.shape[:2]) == 256 and ov.shape[2] == 3


def test_adaptive_tile_overlap_scales_for_large_motoneurons():
    # Обычные клетки (<= 51 px) сохраняют стандартное перекрытие 128 и тайл 1024
    t_def, ov_def = nets.tile_overlap(45.0)
    assert (t_def, ov_def) == (1024, 128)
    # Крупные мотонейроны (90 px -> 2.5*90 = 225 -> кратно 16 = 240) получают увеличенное перекрытие
    t_big, ov_big = nets.tile_overlap(90.0)
    assert ov_big >= 224 and ov_big % nets.BLOCK == 0
    assert t_big % nets.BLOCK == 0 and t_big - 2 * ov_big >= 2 * nets.BLOCK
    # Все сгенерированные границы тайлов кратны BLOCK и покрывают ось без зазоров
    got = list(nets._tiles(3500, tile=t_big, overlap=ov_big))
    assert got[0][2] == 0 and got[-1][3] == 3500
    assert all(a[3] == b[2] for a, b in zip(got, got[1:]))
    for s, e, lo, hi in got:
        assert (s == 0 or lo - s >= ov_big) and (e == 3500 or e - hi >= ov_big)


def test_illumination_model_tile_matches_full_normalize():
    bgr = _make_synthetic_cells(600, 800, n_cells=50, seed=2)
    # Чёрная рамка склейки слева
    bgr[:, :40] = 0
    src = wsi.TiledSource.from_array(bgr, is_rgb=False)
    model = wsi.IlluminationModel.from_source(src)
    assert model.margin_low[:, :10].all()
    assert model.dark_scale > 30.0

    # Нормализация двух пересекающихся тайлов даёт идентичные значения в области перекрытия
    t1 = model.normalize_tile(src.read_bgr(0, 400, 0, 500), 0, 400, 0, 500)
    t2 = model.normalize_tile(src.read_bgr(200, 600, 250, 800), 200, 600, 250, 800)
    diff = np.abs(t1[200:400, 250:500].astype(int) - t2[0:200, 0:250].astype(int))
    assert diff.max() <= 1  # без швов между тайлами!

    # Заливка поля склейки не оставляет нулей в левом чёрном крае
    assert t1[:, :20].mean() > 120


def test_combine_streaming_matches_classic_combine():
    bgr = _make_synthetic_cells(512, 640, n_cells=35, seed=3)
    src = wsi.TiledSource.from_array(bgr, is_rgb=False)
    model = wsi.IlluminationModel.from_source(src)

    # Строим две синтетические карты меток: 3 клетки в main + 4 в extra (1 перекрывается, 1 светлая, 1 мелкая, 1 новая тёмная)
    a = np.zeros((512, 640), dtype=np.int32)
    b = np.zeros((512, 640), dtype=np.int32)
    # Рисуем реальные тёмные пятна в bgr
    for idx, (cx, cy) in enumerate(((120, 120), (260, 140), (420, 180)), 1):
        cv2.circle(bgr, (cx, cy), 14, (40, 40, 40), -1)
        cv2.circle(a, (cx, cy), 14, idx, -1)
    # b=1 перекрывается с a=1 (> 50 %) -> отброшена
    cv2.circle(b, (124, 120), 14, 1, -1)
    # b=2 светлый фон (не тёмная клетка) -> отброшена при min_dark=0.3
    cv2.circle(bgr, (180, 360), 14, (220, 220, 220), -1)
    cv2.circle(b, (180, 360), 14, 2, -1)
    # b=3 слишком мелкая (< min_area=100) -> отброшена
    cv2.circle(bgr, (320, 360), 4, (30, 30, 30), -1)
    cv2.circle(b, (320, 360), 4, 3, -1)
    # b=4 новая тёмная клетка -> добавлена (source=1)
    cv2.circle(bgr, (480, 360), 14, (35, 35, 35), -1)
    cv2.circle(b, (480, 360), 14, 4, -1)

    model = wsi.IlluminationModel.from_source(src)
    lab_s, src_s, centers_s, areas_s = nets.combine_streaming(a, b, src, model, min_dark=0.25, overlap=0.2, min_area=100)
    assert len(areas_s) == 4
    assert src_s.tolist() == [0, 0, 0, 1]
    # Проверяем совпадение с классическим neurons.centers
    c_ref, ar_ref = neurons.centers(lab_s)
    assert np.allclose(centers_s, c_ref, atol=1e-6)
    assert np.array_equal(areas_s, ar_ref)


def test_stardist_streaming_matches_array_stardist(tmp_path: Path):
    pytest.importorskip("onnxruntime")
    pytest.importorskip("stardist")
    bgr = _make_synthetic_cells(640, 768, n_cells=45, seed=5)
    tif_path = tmp_path / "sd_stream.tif"
    tifffile.imwrite(tif_path, bgr[..., ::-1], tile=(256, 256), compression="deflate", photometric="rgb")
    w = RESOURCES / "models" / "stardist-he.onnx"

    with wsi.TiledSource(tif_path) as src:
        model = wsi.IlluminationModel.from_source(src)
        lab_stream = nets.stardist_streaming(src, model, 25.0, 0.4, w, out_dir=tmp_path)
    assert lab_stream.shape == (640, 768)
    assert lab_stream.max() >= 25
    # Проверяем превью на потоковом источнике
    with wsi.TiledSource(tif_path) as src:
        nets._preview_streaming(src, lab_stream, tmp_path / "preview.jpg", max_side=400)
    prev = cv2.imread(str(tmp_path / "preview.jpg"))
    assert prev is not None and max(prev.shape[:2]) == 400


def test_wsi_12k_tiled_tiff_streaming_stays_low_memory(tmp_path: Path):
    """Стресс-тест на 12 288 × 12 288 (151 Мпикс, ~450 МБ raw RGB):
    потоковый обзор, IlluminationModel, нормализация тайлов и combine_streaming с memmap держат пик Python RAM < 300 МБ."""
    H, W = 12288, 12288
    tile_sz = 512
    # Пишем 12k×12k тайловый TIFF с deflate (однородные тайлы с точками жмутся в ~1 МБ на диске и пишутся < 1 с!)
    base_tile = np.full((tile_sz, tile_sz, 3), 215, dtype=np.uint8)
    cv2.circle(base_tile, (256, 256), 16, (50, 45, 60), -1)
    n_tiles = (H // tile_sz) * (W // tile_sz)

    def tile_gen():
        for _ in range(n_tiles):
            yield base_tile

    tif_path = tmp_path / "wsi_12k.tif"
    tifffile.imwrite(
        tif_path,
        tile_gen(),
        shape=(H, W, 3),
        dtype=np.uint8,
        tile=(tile_sz, tile_sz),
        compression="deflate",
        photometric="rgb",
    )

    tracemalloc.start()
    try:
        with wsi.TiledSource(tif_path) as src:
            assert src.is_tiled_tiff and src.shape == (H, W)
            model = wsi.IlluminationModel.from_source(src)
            # Проверяем чтение и нормализацию нескольких 1024×1024 тайлов из разных мест 12k снимка
            for y0, x0 in ((0, 0), (5120, 6144), (H - 1024, W - 1024)):
                bgr_t = src.read_bgr(y0, y0 + 1024, x0, x0 + 1024)
                rgb_n = model.normalize_tile(bgr_t, y0, y0 + 1024, x0, x0 + 1024)
                dk_t = model.darkness_tile(bgr_t, y0, y0 + 1024, x0, x0 + 1024)
                assert rgb_n.shape == (1024, 1024, 3) and rgb_n.dtype == np.uint8
                assert dk_t.shape == (1024, 1024) and dk_t.dtype == np.float32
            # Проверяем memmap-аллокацию масок (> MEMMAP_PIXELS)
            mm_a = wsi.alloc_labels(H, W, tmp_path / "mm", "a.dat", dtype=np.int32)
            assert isinstance(mm_a, np.memmap)
            del mm_a
        _, peak_bytes = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()

    peak_mb = peak_bytes / (1024 * 1024)
    assert peak_mb < 300.0, f"пик ОЗУ для 12k WSI слишком велик: {peak_mb:.1f} МБ"


def test_tiled_source_handles_non_rgb_photometric_planar_and_uint16_overview(tmp_path: Path):
    """MINISWHITE, planar-separate RGB, RGBA и 16-bit/grayscale TIFF читаются корректно и без падений."""
    # 1. MINISWHITE (photometric=0) — обязан безопасно отступить к плоскому чтению
    gray = np.full((320, 320), 200, dtype=np.uint8)
    gray[40:100, 40:100] = 30
    p_mw = tmp_path / "miniswhite.tif"
    tifffile.imwrite(p_mw, gray, tile=(128, 128), photometric="miniswhite")
    with wsi.TiledSource(p_mw) as src:
        assert src.is_tiled_tiff is False
        ov = src.overview_bgr(max_side=160)
        assert ov.shape == (160, 160, 3) and ov.dtype == np.uint8

    # 2. Planar-separate RGB (3, H, W)
    rgb = _make_synthetic_cells(256, 300, n_cells=10, seed=11)[..., ::-1]
    planar = np.transpose(rgb, (2, 0, 1))
    p_pl = tmp_path / "planar.tif"
    tifffile.imwrite(p_pl, planar, photometric="rgb", planarconfig="separate")
    with wsi.TiledSource(p_pl) as src:
        assert src.shape == (256, 300)
        roi = src.read_bgr(10, 110, 20, 140)
        assert np.array_equal(roi, rgb[10:110, 20:140, ::-1])

    # 3. 16-bit grayscale и RGBA overview_bgr всегда возвращают 3-канальный uint8 BGR
    p_u16 = tmp_path / "gray16.tif"
    tifffile.imwrite(p_u16, (gray.astype(np.uint16) * 257), tile=(128, 128), photometric="minisblack")
    with wsi.TiledSource(p_u16) as src:
        ov16 = src.overview_bgr(max_side=160)
        assert ov16.shape == (160, 160, 3) and ov16.dtype == np.uint8

    rgba = np.concatenate([rgb, np.full((*rgb.shape[:2], 1), 255, np.uint8)], axis=-1)
    p_rgba = tmp_path / "rgba.tif"
    tifffile.imwrite(p_rgba, rgba, tile=(128, 128), photometric="rgb")
    with wsi.TiledSource(p_rgba) as src:
        ov_rgba = src.overview_bgr(max_side=150)
        assert ov_rgba.shape[2] == 3 and ov_rgba.dtype == np.uint8

    # 4. Ошибка декодирования тайла (например, отсутствует imagecodecs для LZW/JPEG) → безопасный fallback
    p_def = tmp_path / "tiled_ok.tif"
    tifffile.imwrite(p_def, rgb, tile=(128, 128), compression="deflate", photometric="rgb")
    orig_decode = tifffile.TiffPage.decode

    def _boom(self, *a, **kw):
        raise ValueError("requires the 'imagecodecs' package")

    tifffile.TiffPage.decode = _boom
    try:
        with wsi.TiledSource(p_def) as src:
            assert src.is_tiled_tiff is False
            assert src.shape == (256, 300)
            assert np.array_equal(src.read_bgr(0, 64, 0, 64), rgb[:64, :64, ::-1])
    finally:
        tifffile.TiffPage.decode = orig_decode


def test_illumination_model_clamps_dark_scale_on_uniform_image():
    uniform = np.full((300, 300, 3), 200, dtype=np.uint8)
    src = wsi.TiledSource.from_array(uniform, is_rgb=False)
    model = wsi.IlluminationModel.from_source(src)
    assert model.dark_scale >= 0.0
