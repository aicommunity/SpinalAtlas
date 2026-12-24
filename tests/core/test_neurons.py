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


def test_match_counts_doubtful_neither_way():
    lab = np.zeros((100, 200), np.int32)
    lab[20:40, 20:40], lab[20:40, 90:110], lab[60:80, 150:170] = 1, 2, 3
    pts, sure = np.array([(30, 30), (100, 30), (50, 85)]), np.array([True, False, True])
    assert neurons.match(lab, pts, sure) == {"tp": 1, "fp": 1, "fn": 1}


def test_one_blob_on_two_cells_is_one_hit_and_one_miss():
    lab = np.zeros((100, 100), np.int32)
    lab[20:40, 10:80] = 1
    assert neurons.match(lab, np.array([(20, 30), (70, 30)]), np.array([True, True])) == {"tp": 1, "fp": 0, "fn": 1}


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
