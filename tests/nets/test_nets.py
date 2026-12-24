import numpy as np
import pytest

from spinalatlas.core import nets
from spinalatlas.core.paths import RESOURCES


def test_tiles_cover_axis_once():
    for n in (16, 64, 1008, 1024, 1040, 1808, 5600):
        got = list(nets._tiles(n))
        assert got[0][2] == 0 and got[-1][3] == n and all(a[3] == b[2] for a, b in zip(got, got[1:]))
        for s, e, lo, hi in got:
            assert e - s <= nets.TILE and not (s % 16 or lo % 16 or hi % 16)
            assert (s == 0 or lo - s >= nets.OVERLAP) and (e == n or e - hi >= nets.OVERLAP)  # запас с каждой внутренней стороны


def test_tiling_does_not_change_result(monkeypatch):
    pytest.importorskip("onnxruntime")
    pytest.importorskip("stardist")
    import cv2
    rng = np.random.default_rng(1)
    img = np.full((700, 900, 3), 225, np.uint8)
    for x, y in rng.integers(30, [870, 670], (60, 2)):
        cv2.ellipse(img, (int(x), int(y)), (14, 10), int(rng.integers(0, 180)), 0, 360, (90, 70, 110), -1, cv2.LINE_AA)
    w = RESOURCES / "models" / "stardist-he.onnx"
    whole = nets.stardist(img, 25, 0.4, w)
    monkeypatch.setattr(nets, "TILE", 512)
    parts = nets.stardist(img, 25, 0.4, w)
    assert whole.max() > 25 and whole.max() == parts.max() and ((whole > 0) == (parts > 0)).mean() > 0.9999


def test_changed_weights_are_not_used(tmp_path, monkeypatch):
    monkeypatch.setattr(nets, "folders", lambda: [tmp_path, tmp_path, tmp_path])
    m = {"stardist": {"title": "т", "file": "a.bin", "size": 3, "sha256": "0" * 64, "url": None}}
    monkeypatch.setattr(nets, "catalog", lambda: m)
    (tmp_path / "a.bin").write_bytes(b"abc")
    with pytest.raises(FileNotFoundError):
        nets.find_model("stardist")
    m["stardist"]["sha256"] = "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad"
    assert nets.find_model("stardist") == tmp_path / "a.bin"
    (tmp_path / "a.bin").write_bytes(b"abd")
    with pytest.raises(FileNotFoundError):  # запомненная проверка не спасает подменённый файл
        nets.find_model("stardist")
