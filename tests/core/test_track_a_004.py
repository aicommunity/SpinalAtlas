"""Регрессионные тесты Трека A (0.0.4): ядро, сети, оценка гистолога, релокация и валидация установщика."""
from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

import numpy as np
from shapely.geometry import Polygon, mapping

from spinalatlas.core import nets, neurons, outline_net, segment, sequence, synthetic

ROOT = Path(__file__).resolve().parents[2]


def _load_module(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    assert spec and spec.loader
    spec.loader.exec_module(mod)
    return mod


def test_by_areas_matches_offcenter_click_inside_large_motoneuron():
    """Клик внутри крупного мотонейрона дальше tol от центра должен засчитываться как TP, а не FP+FN."""
    lab = np.zeros((120, 120), np.int32)
    # Крупный мотонейрон 40x40 (центр в (60, 60)), клик в углу клетки (42, 42) — расстояние ~25.5 > tol=15
    lab[40:81, 40:81] = 7
    xy, _, ids = neurons.labeled_centers(lab)
    area = {"name": "V1", "x": 10, "y": 10, "width": 100, "height": 100}
    marked = [{"x": 42.0, "y": 42.0, "sure": True}]

    without_mask = neurons.by_areas(xy, marked, [area], tol=15.0)
    assert without_mask["total"]["tp"] == 0 and without_mask["total"]["fp"] == 1 and without_mask["total"]["fn"] == 1

    with_mask = neurons.by_areas(xy, marked, [area], tol=15.0, labels=lab, ids=ids)
    assert with_mask["total"]["tp"] == 1 and with_mask["total"]["fp"] == 0 and with_mask["total"]["fn"] == 0


def test_merge_tile_masks_fast_vectorized_dedup():
    """Однопроходная склейка тайлов сохраняет уникальные клетки, пропускает обрезанные и дедуплицирует швы."""
    canvas = np.zeros((200, 200), np.int32)
    tile1 = np.zeros((120, 120), np.int32)
    tile1[20:35, 20:35] = 1  # внутри зоны ответственности [0..100, 0..100)
    tile1[95:110, 50:65] = 2  # центр y=102 >= 100 (вне зоны)
    tile1[115:120, 20:30] = 3  # касается нижнего края тайла -> cut_ids
    nxt = nets._merge_tile_masks(canvas, tile1, 0, 0, 0, 100, 0, 100, 200, 200, 1)
    assert nxt == 2
    assert set(np.unique(canvas)) == {0, 1}

    # Второй тайл с той же клеткой в зоне перекрытия (>30% пересечения) не должен дублироваться
    tile2 = np.zeros((120, 120), np.int32)
    tile2[20:35, 20:35] = 5  # в глобальных координатах (20..35, 20..35) уже занято
    tile2[60:75, 60:75] = 6  # новая клетка в зоне [0..100, 0..100)
    nxt2 = nets._merge_tile_masks(canvas, tile2, 0, 0, 0, 100, 0, 100, 200, 200, nxt)
    assert nxt2 == 3
    assert set(np.unique(canvas)) == {0, 1, 2}


def test_outline_net_excludes_interior_glass_hole(monkeypatch):
    """Дырка со стеклом внутри среза (p0=0.98, p2=0.015 > p1=0.005) не должна попадать в серое вещество."""
    h, w = 128, 128
    p = np.zeros((h, w, 3), np.float32)
    p[..., 0] = 1.0  # стекло снаружи
    # Внешнее кольцо белого вещества
    p[20:108, 20:108] = [0.05, 0.85, 0.10]
    # Серое вещество в центре
    p[44:84, 44:84] = [0.05, 0.15, 0.80]
    # Внутренний разрыв/дырка: стекло p0=0.98, при этом случайно p2 > p1
    p[56:72, 56:72] = [0.98, 0.005, 0.015]

    monkeypatch.setattr(outline_net, "_look", lambda img, x, y, side: (p, (64.0, 64.0), 0.9))
    res = outline_net.find(np.zeros((h, w, 3), np.uint8))
    assert res is not None
    assert res["cord"][64, 64] == 1  # залито в cord
    assert res["gm"][64, 64] == 0    # но НЕ включено в gm!
    assert res["gm"][48, 48] == 1


def test_segment_myelin_skips_unet_when_manual_gray_and_cord(monkeypatch):
    """При заданных вручную контурах серого и всего среза 12 проходов U-Net не вызываются."""
    img, truth = synthetic.section("L4_M", "myelin", seed=7)
    called = []
    monkeypatch.setattr(outline_net, "find", lambda *a, **k: called.append(1))
    gm_ring = np.array(Polygon(truth["gray_matter"]["coordinates"][0]).exterior.coords).tolist()
    cord_ring = np.array(Polygon(truth["cord"]["coordinates"][0]).exterior.coords).tolist()
    s = segment.myelin(img, gray=gm_ring, edge=cord_ring, how="checked", trim_tongue=True)
    assert called == []
    assert s["gm"].any() and s["cord"].any()


def test_eval_histologist_region_dice_filters_to_primary_position(tmp_path):
    """_region_dice должен оценивать только ведущую позицию, а не объединение всех 3 кандидатов."""
    if str(ROOT / "tools") not in sys.path:
        sys.path.insert(0, str(ROOT / "tools"))
    ev = _load_module("eval_histologist_test", ROOT / "tools" / "eval_histologist.py")
    p_main = Polygon([(0, 0), (10, 0), (10, 10), (0, 10)])
    p_alt = Polygon([(20, 0), (40, 0), (40, 20), (20, 20)])
    geo = tmp_path / "contours.geojson"
    geo.write_text(json.dumps({
        "type": "FeatureCollection",
        "features": [
            {"type": "Feature", "geometry": mapping(p_main), "properties": {"origin": "atlas", "name": "I", "candidate": "L4_M", "weight": 0.7}},
            {"type": "Feature", "geometry": mapping(p_alt), "properties": {"origin": "atlas", "name": "I", "candidate": "L5_M", "weight": 0.3}},
        ],
    }), encoding="utf-8")
    a1, a23 = ev._region_dice(geo, {"I": p_main}, primary_pos="L4_M")
    assert a1 == 1.0 and a23 == 1.0
    a1_auto, a23_auto = ev._region_dice(geo, {"I": p_main})
    assert a1_auto == 1.0 and a23_auto == 1.0


def test_sequence_decode_distance_scales_transitions_for_kittens():
    """Декодер расстояний для котёнка учитывает короткую длину сегментов (оценённый speed > 1)."""
    n = 6
    obs = []
    # Реалистичный рост площади серого вещества в поясничном утолщении L1..L6 у котёнка
    grays = (0.7, 0.85, 1.05, 1.35, 1.7, 1.85)
    whites = (1.9, 1.95, 2.0, 2.05, 1.95, 1.7)
    for seg_i, g, w in zip((21, 22, 23, 24, 25, 26), grays, whites):  # L1..L6
        p = np.full(sequence.N_SEG, 0.002)
        p[seg_i] = 0.85
        p /= p.sum()
        obs.append(sequence.Observation(profile=p, gray_mm2=g, white_mm2=w, stain="myelin", age_group="young"))
    # У котёнка шаг между L1..L6 ~4 мм (вдвое короче взрослого ~9.5 мм)
    rows = sequence.decode_distance([0.0, 4.0, 8.0, 12.0, 16.0, 20.0], obs, age_group="young")
    assert len(rows) == n
    assert rows[0]["joint"] in ("L1", "L2") and rows[-1]["joint"] in ("L5", "L6", "L7")


def test_relocate_runtime_rewrites_pth_and_script_py(tmp_path):
    """relocate_runtime обновляет .pth и Scripts/*-script.py и проверяет отсутствие старых путей."""
    rel = _load_module("relocate_runtime_test", ROOT / "installer" / "build" / "relocate_runtime.py")
    old_rt = tmp_path / "r" / "old123"
    new_rt = tmp_path / "r" / "new456"
    scripts = new_rt / "python" / "Scripts"
    sp = new_rt / "python" / "Lib" / "site-packages"
    scripts.mkdir(parents=True)
    sp.mkdir(parents=True)
    new_py = new_rt / "python" / "python.exe"
    new_py.write_bytes(b"")
    pth = sp / "_editable.pth"
    pth.write_text(f"{old_rt}\\python\\src\n", encoding="utf-8")
    scr = scripts / "demo-script.py"
    scr.write_text(f"#!{old_rt}\\python\\python.exe\nprint('ok')\n", encoding="utf-8")

    assert "site-packages/_editable.pth" in rel.find_stale_references(scripts, str(old_rt))
    assert "demo-script.py" in rel.find_stale_references(scripts, str(old_rt))
    stats = rel.relocate_runtime(old_rt, new_rt, new_py)
    assert stats["texts"] == 2
    assert rel.find_stale_references(scripts, str(old_rt)) == []
    assert str(new_rt) in pth.read_text(encoding="utf-8")
    assert str(new_rt) in scr.read_text(encoding="utf-8")


def test_runtime_validation_checks_removed_packages(tmp_path):
    """runtime_validation.versions падает, если пакет из списка удалённых всё ещё установлен."""
    from importlib import metadata
    rv = _load_module("runtime_validation_test", ROOT / "installer" / "build" / "runtime_validation.py")
    lock = tmp_path / "empty.lock"
    lock.write_text("", encoding="utf-8")
    manifest = {"product_version": metadata.version("spinalatlas")}
    assert "пакетов 1" in rv.versions(lock, manifest, removed=["nonexistent-package-xyz-999"])
    try:
        rv.versions(lock, manifest, removed=["pytest"])
    except RuntimeError as exc:
        assert "не удалён" in str(exc)
    else:
        raise AssertionError("Ожидалась ошибка, что пакет pytest не удалён")
