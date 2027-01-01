import cv2
import numpy as np

from spinalatlas.core import neurons


def scene():
    img = np.full((400, 500, 3), (150, 160, 170), np.uint8)
    img[:, 250:] -= 25  # неравномерный фон
    for c in ((80, 80), (110, 80), (300, 100), (400, 300)):  # первые две слиплись
        cv2.circle(img, c, 17, (45, 40, 50), -1)
    cv2.line(img, (300, 100), (460, 180), (70, 60, 75), 4)  # отросток
    return img


def test_classic_splits_touching_and_ignores_dendrite():
    lab = neurons.detect_classic(scene(), threshold=0.35, opening=5, split=0.1, min_radius=6, min_area=100)
    c, _ = neurons.centers(lab)
    assert len(c) == 4
    for p in ((80, 80), (110, 80), (300, 100), (400, 300)):
        assert np.linalg.norm(c - p, axis=1).min() < 5


def test_sparse_labels_have_no_phantom_centers_or_shifted_sources(tmp_path):
    from spinalatlas.core.pipeline_neun import load_cells
    labels = np.zeros((3, 25), np.int32)
    ids = np.array([1, 3, *range(5, 23)])
    labels[:, :len(ids)] = ids
    source = np.arange(22) % 2
    path = tmp_path / "cells.npz"
    np.savez(path, labels=labels, source=source)
    with np.errstate(divide="raise", invalid="raise"):
        xy, area, origins = load_cells({"cells": str(path)})
        counts = neurons.match(labels, np.array([[1, 0]]), np.array([True]), tol=0.1)
    assert counts == {"tp": 1, "fp": 19, "fn": 0}
    assert np.array_equal(xy[:, 0], np.arange(20)) and np.all(xy[:, 1] == 1)
    assert np.all(area == 3) and np.array_equal(origins, source[ids - 1])
    empty, areas = neurons.centers(np.zeros((2, 2), np.int32))
    assert empty.shape == (0, 2) and len(areas) == 0


def test_match_counts_doubtful_neither_way():
    lab = np.zeros((100, 200), np.int32)
    lab[20:40, 20:40], lab[20:40, 90:110], lab[60:80, 150:170] = 1, 2, 3
    pts, sure = np.array([(30, 30), (100, 30), (50, 85)]), np.array([True, False, True])
    assert neurons.match(lab, pts, sure) == {"tp": 1, "fp": 1, "fn": 1}


def test_one_blob_on_two_cells_is_one_hit_and_one_miss():
    lab = np.zeros((100, 100), np.int32)
    lab[20:40, 10:80] = 1
    assert neurons.match(lab, np.array([(20, 30), (70, 30)]), np.array([True, True])) == {"tp": 1, "fp": 0, "fn": 1}


def test_combine_split_merged_separates_touching_and_protects_giant_motoneuron():
    from spinalatlas.core import nets, wsi

    h, w = 220, 260
    img = np.full((h, w, 3), 210, np.uint8)
    main = np.zeros((h, w), np.int32)
    extra = np.zeros((h, w), np.int32)

    # 1. Две слипшиеся клетки: Cellpose выдал один контур (id=1), StarDist — два ядра (id=1, 2), покрывающие > 60%
    cv2.rectangle(main, (20, 30), (80, 70), 1, -1)
    cv2.rectangle(extra, (22, 32), (48, 68), 1, -1)
    cv2.rectangle(extra, (52, 32), (78, 68), 2, -1)
    cv2.rectangle(img, (20, 30), (80, 70), (50, 50, 50), -1)

    # 2. Крупный мультиполярный мотонейрон (id=2, 100x80 = 8000 px): два мелких осколка StarDist (< 20% площади)
    cv2.rectangle(main, (120, 30), (220, 110), 2, -1)
    cv2.rectangle(extra, (130, 40), (150, 60), 3, -1)
    cv2.rectangle(extra, (180, 80), (200, 100), 4, -1)
    cv2.rectangle(img, (120, 30), (220, 110), (45, 45, 45), -1)

    # 3. Независимая клетка только у StarDist (id=5)
    cv2.rectangle(extra, (30, 140), (60, 170), 5, -1)
    cv2.rectangle(img, (30, 140), (60, 170), (60, 60, 60), -1)

    dark = np.where((main > 0) | (extra > 0), 100.0, 0.0).astype(np.float32)

    # По умолчанию split_merged=False: 2 объекта Cellpose + 1 StarDist = 3
    lab_off, src_off = neurons.combine(main, extra, dark, scale=100.0, min_dark=0.1, overlap=0.2, split_merged=False)
    assert int(lab_off.max()) == 3
    assert src_off.tolist() == [0, 0, 1]

    # При split_merged=True: слипшаяся пара разделена на 2 StarDist, крупный мотонейрон сохранён целиком -> 4 клетки
    lab_on, src_on = neurons.combine(main, extra, dark, scale=100.0, min_dark=0.1, overlap=0.2, split_merged=True)
    assert int(lab_on.max()) == 4
    assert src_on.tolist() == [0, 1, 1, 1]
    assert int((lab_on[30:111, 120:221] > 0).sum()) == int((main == 2).sum())  # мотонейрон не раздроблен

    # Потоковый combine_streaming даёт идентичный результат и возвращает dark_mean
    src_obj = wsi.TiledSource.from_array(img, is_rgb=False)
    model = wsi.IlluminationModel.from_source(src_obj)
    lab_st, src_st, centers_st, areas_st, dark_mean = nets.combine_streaming(
        main, extra, src_obj, model, min_dark=0.1, overlap=0.2, min_area=50, split_merged=True, return_dark=True,
    )
    assert int(lab_st.max()) == 4
    assert src_st.tolist() == [0, 1, 1, 1]
    assert len(centers_st) == 4 and len(areas_st) == 4 and len(dark_mean) == 4
    assert np.all(dark_mean > 0)


def test_calibrate_thresholds_improves_f1_with_dark_and_area(tmp_path):
    from spinalatlas.core import io

    h, w = 240, 260
    img = np.full((h, w, 3), 220, np.uint8)
    lab = np.zeros((h, w), np.int32)

    # 3 настоящих тёмных крупных нейрона (площадь ~314 px, темнота ~160)
    true_pts = [(50, 60), (120, 60), (190, 60)]
    for idx, (cx, cy) in enumerate(true_pts, start=1):
        cv2.circle(lab, (cx, cy), 10, idx, -1)
        cv2.circle(img, (cx, cy), 10, (55, 55, 55), -1)

    # 2 ложных светлых крупных пятна (площадь ~314 px, темнота ~10)
    for idx, (cx, cy) in enumerate([(60, 150), (130, 150)], start=4):
        cv2.circle(lab, (cx, cy), 10, idx, -1)
        cv2.circle(img, (cx, cy), 10, (208, 208, 208), -1)

    # 1 ложная мелкая тёмная точка (площадь ~50 px, темнота ~160)
    cv2.circle(lab, (200, 150), 4, 6, -1)
    cv2.circle(img, (200, 150), 4, (55, 55, 55), -1)

    control = {
        "areas": [{"name": "У1", "x": 10, "y": 10, "width": 230, "height": 200}],
        "points": [{"x": x, "y": y, "sure": True} for x, y in true_pts],
    }

    # Быстрый путь с готовыми dark_mean/dark_scale
    dark_mean = np.array([160.0, 160.0, 160.0, 10.0, 10.0, 160.0], dtype=np.float32)
    res_fast = neurons.calibrate_thresholds(
        lab, control, dark_mean=dark_mean, dark_scale=160.0, current_min_dark=0.0, current_min_area=40, um_per_px=2.0,
    )
    assert res_fast["has_darkness"] is True
    assert res_fast["improved"] is True
    assert res_fast["current"]["tp"] == 3 and res_fast["current"]["fp"] == 3
    assert res_fast["best"]["tp"] == 3 and res_fast["best"]["fp"] == 0 and res_fast["best"]["f1"] == 1.0
    assert res_fast["best"]["min_dark"] >= 0.1
    assert res_fast["best"]["min_area"] >= 60
    assert "min_area_um2" in res_fast["best"]

    # Резервный путь для старых cells.npz (без dark_mean, по исходному снимку)
    img_path = tmp_path / "neun.png"
    io.imwrite(img_path, img)
    res_fb = neurons.calibrate_thresholds(
        lab, control, image_path=img_path, current_min_dark=0.0, current_min_area=40,
    )
    assert res_fb["has_darkness"] is True
    assert res_fb["improved"] is True
    assert res_fb["best"]["f1"] == 1.0 and res_fb["best"]["fp"] == 0


def test_combine_uint16_no_nep50_overflow():
    """combine не переполняет uint16, если сумма max(main) + max(extra) превышает 65535."""
    main = np.zeros((30, 30), dtype=np.uint16)
    extra = np.zeros((30, 30), dtype=np.uint16)
    main[2:10, 2:10] = 65530
    extra[15:25, 15:25] = 20
    dark = np.where((main > 0) | (extra > 0), 100.0, 0.0).astype(np.float32)
    lab, src = neurons.combine(main, extra, dark, scale=100.0, min_dark=0.1, overlap=0.2)
    assert lab.dtype == np.int32
    assert int(lab.max()) == 2
    assert src.tolist() == [0, 1]
    assert int((lab[2:10, 2:10] == 1).sum()) == 64
    assert int((lab[15:25, 15:25] == 2).sum()) == 100


def test_calibrate_overlapping_roi_uses_full_cell_and_handles_flat_image(tmp_path):
    """Перекрывающиеся контрольные участки берут темноту по более полному окну, а плоский снимок не падает."""
    from spinalatlas.core import io

    h, w = 220, 340
    img = np.full((h, w, 3), 220, np.uint8)
    lab = np.zeros((h, w), np.int32)
    # Клетка 1 (x=180..200): слева светлая кромка (180..184), справа тёмное ядро (184..200)
    lab[80:100, 180:200] = 1
    img[80:100, 180:184] = 215
    img[80:100, 184:200] = 40
    img_path = tmp_path / "overlap.png"
    io.imwrite(img_path, img)

    # При tol=15 pad=96: участок А (x+w=88 -> x1=184) цепляет только 4 светлых столбца, участок Б — всю клетку (20 столбцов)
    areas = [
        {"name": "А", "x": 10, "y": 50, "width": 78, "height": 100},
        {"name": "Б", "x": 170, "y": 50, "width": 80, "height": 100},
    ]
    rel = neurons._cell_rel_darkness_from_image(lab, np.array([1], dtype=np.int32), areas, img_path, 15.0)
    assert rel is not None and rel[0] > 0.7

    # Однородный плоский снимок (dark_scale == 0): возвращает None и не делит на ноль
    flat_path = tmp_path / "flat.png"
    io.imwrite(flat_path, np.full((120, 120, 3), 200, np.uint8))
    rel_flat = neurons._cell_rel_darkness_from_image(
        lab[:120, :120], np.array([1], dtype=np.int32), [{"name": "Ф", "x": 0, "y": 0, "width": 120, "height": 120}], flat_path, 15.0
    )
    assert rel_flat is None


def test_label_editor_changes_only_its_tile(tmp_path):
    import pytest
    pytest.importorskip("napari")
    from napari.components import ViewerModel

    from spinalatlas.core import evalneu, io
    from spinalatlas.desktop import points
    io.imwrite(tmp_path / "a.png", np.zeros((80, 90, 3), np.uint8))
    (tmp_path / "l.csv").write_text("tile,x,y,sure\nA,10,20,1\nA,30,5,0\nB,1,2,1\n", encoding="utf-8")
    (tmp_path / "c.yaml").write_text(f"image: '{tmp_path / 'a.png'}'\nlabels: '{tmp_path / 'l.csv'}'\nsize: 50\ntiles: {{A: {{zone: z, xy: [5, 5]}}}}\n", encoding="utf-8")
    s = points.setup(ViewerModel(), "A", tmp_path / "c.yaml")
    s["layers"][1].add(np.array([[40, 7]]))
    assert points.save(s) == 3
    got = evalneu.labels({"labels": tmp_path / "l.csv"})
    assert sorted(map(tuple, got["A"][0][got["A"][1]])) == [(7, 40), (10, 20)] and got["A"][0][~got["A"][1]].tolist() == [[30, 5]]
    assert got["B"][0].tolist() == [[1, 2]]
