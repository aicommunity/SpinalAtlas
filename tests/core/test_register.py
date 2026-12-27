import cv2
import numpy as np
import pytest
from shapely.geometry import Polygon

from spinalatlas.core import pipeline, register

GM = Polygon([(0, 0.25), (0.5, 0.5), (0.7, 1.3), (1.2, 1.4), (1.5, 1.2), (1.1, 0.4), (1.3, -0.6), (1.0, -1.2), (0.6, -1.1), (0.4, -0.3), (0, -0.2)]).buffer(0.05).intersection(Polygon([(0, -9), (9, -9), (9, 9), (0, 9)]))


def test_registration_report_has_deterministic_region_order(tmp_path, monkeypatch):
    from spinalatlas.core import evalreg
    atlas = evalreg.atlas.load()
    pair = {key: atlas[key] for key in ("L4_M", "L4_C")}
    monkeypatch.setattr(evalreg.atlas, "load", lambda: pair)
    metrics = evalreg.evaluate({"seed": 1, "strengths": []}, tmp_path)
    for prefix in ("A1 ", "A2-A3 ", "весь атлас, L3-L7, "):
        names = [name for name in metrics if name.startswith(prefix)]
        assert len(names) >= 2 and names == sorted(names)


def test_known_affine_is_recovered_inside():
    f = lambda q: np.c_[90 * q[:, 0], 8 * q[:, 0] + 105 * q[:, 1] + 3]
    target = Polygon(f(np.array(GM.segmentize(0.02).exterior.coords)))
    t = register.fit(GM, target)
    g = register._grid(GM)
    err = np.linalg.norm(t(g) - f(g), axis=1) / (target.bounds[2] - target.bounds[0])
    q = register.quality(t, GM, target)
    assert np.median(err) < 0.01 and q["jacobian_min"] > 0 and q["inverse_error_max"] < 1e-3


def test_no_folds_on_very_different_shape():
    target = Polygon([(0, 30), (40, 30), (45, 90), (60, 90), (60, -20), (140, -60), (20, -90), (0, -20)])
    t = register.fit(GM, target)
    assert register._jacobian(t, register._grid(GM)).min() >= register.MIN_JACOBIAN or t.tps is None


@pytest.mark.parametrize("side", ["left", "right"])
def test_frame_roundtrip_and_direction(side):
    fr = pipeline.Frame((200.0, 150.0), 4.0, side, 0.25)
    p = np.array([(900.0, 500.0), (700.0, 650.0)])
    assert fr.to_image(fr.to_half(p)) == pytest.approx(p)
    lateral = fr.to_image([(10, 0)])[0] - fr.to_image([(0, 0)])[0]
    assert (lateral[0] < 0) == (side == "left") and fr.to_image([(0, 10)])[0][1] < fr.to_image([(0, 0)])[0][1]


def test_tilt_matches_frame():
    m = np.zeros((400, 500), np.uint8)
    for s in (-1, 1):
        cv2.fillPoly(m, [np.round(np.array(GM.exterior.coords) * [s * 100, -100] + [250, 200]).astype(np.int32)], 1)
    r = cv2.warpAffine(m, cv2.getRotationMatrix2D((250, 200), -5, 1), (500, 400), flags=cv2.INTER_NEAREST)
    tilt, sym = pipeline.axis_tilt(r, (250.0, 200.0))
    assert tilt == pytest.approx(5, abs=0.5) and sym > 0.95
    fr = pipeline.Frame((250.0, 200.0), tilt, "right", 1.0)
    px = np.round(fr.to_image([(100, 110)])[0]).astype(int)
    assert r[px[1], px[0]] == 1
    top = fr.to_image([(0, 100)])[0]  # ось снимка наклонена так же, как повёрнутая маска
    want = cv2.getRotationMatrix2D((250, 200), -5, 1) @ np.array([250, 100, 1])
    assert np.linalg.norm(top - want) < 2
