"""Проверка расчёта числовых профилей на открытых и искусственных масках."""
import cv2
import numpy as np
import pytest

from spinalatlas.core import evidence, level
from spinalatlas.core.paths import resolve


def _sample():
    cord = np.zeros((220, 260), np.uint8)
    cv2.ellipse(cord, (130, 110), (116, 89), 0, 0, 360, 1, -1)
    gray = np.zeros_like(cord)
    for sign in (-1, 1):
        cv2.ellipse(gray, (130 + sign * 35, 92), (10, 32), sign * 20, 0, 360, 1, -1)
        cv2.ellipse(gray, (130 + sign * 43, 133), (28, 22), 0, 0, 360, 1, -1)
    cv2.rectangle(gray, (92, 104), (168, 115), 1, -1)
    sides = {name: level.from_masks(gray, cord, (130.0, 110.0), name) for name in ("left", "right")}
    return {"gm": gray, "cord": cord}, sides


def _known(rows):
    with np.load(resolve("pkg:evidence/donors.npz"), allow_pickle=False) as data:
        halves = np.unpackbits(data["halves"][rows], axis=-1, count=120).astype(bool)
        masks = np.unpackbits(data["masks"][rows], axis=-1, count=161).astype(bool)
        return halves, data["fraction"][rows], data["ratio"][rows], masks


def test_shared_geometry_and_prior_refusal():
    image, sides = _sample()
    result = evidence.predict(image, sides)
    for key in ("base", "mean480", "learned"):
        assert result[key].shape == (1, 33) and np.all(result[key] >= 0)
        np.testing.assert_allclose(result[key].sum(), 1)
    masks = result["masks"]
    assert masks.shape == (1, 2, 161, 161) and masks.dtype == np.bool_
    assert not np.any(masks[:, 0] & ~masks[:, 1])
    assert 8300 < masks[0, 1].sum() < 8600
    assert result["mass_1"][0] > 0.5 and result["accepted"].tolist() == [True]
    invalid = evidence.predict(image, sides, trusted=False)
    np.testing.assert_array_equal(invalid["base"], result["base"])
    assert invalid["valid_geometry"].tolist() == invalid["accepted"].tolist() == [False]


def test_two_routes_and_independent_rows():
    # Подмножество STEP. Контрольные значения получены при исключении всех срезов Harnie.
    inputs = _known([139, 199])
    result = evidence.profiles(*inputs, holdout=1)
    assert [level.SEGMENTS[k] for k in result["mean480"].argmax(1)] == ["C5", "T10"]
    assert [level.SEGMENTS[k] for k in result["learned"].argmax(1)] == ["L4", "T9"]
    np.testing.assert_allclose(result["base"][0], result["learned"][0])
    np.testing.assert_allclose(result["base"][1], result["mean480"][1])
    np.testing.assert_allclose(result["base"].max(1), [0.80980955, 0.26159214], atol=1e-5)
    np.testing.assert_allclose(result["mass_1"], [0.93675424, 0.60687426], atol=1e-5)
    for i in [1, 0]:
        one = evidence.profiles(*(v[i:i+1] for v in inputs), holdout=1)
        for key in result:
            np.testing.assert_allclose(one[key][0], result[key][i], atol=1e-10)


@pytest.mark.parametrize("fold,row,peak", [(3, 0, 0.32263145), (5, 68, 0.51633628), (None, 68, 0.51133786)])
def test_separate_calibrations(fold, row, peak):
    # Для фотографии и для проверки на кошке 5 доноры совпадают, температура отличается.
    result = evidence.profiles(*_known([row]), holdout=fold)
    assert result["base"].max() == pytest.approx(peak, abs=1e-5)


def test_malformed_inputs():
    image, sides = _sample()
    image["gm"][0, 0] = 1
    with pytest.raises(ValueError, match="вложенные"):
        evidence.predict(image, sides)
    halves, fraction, ratio, masks = _known([139])
    with pytest.raises(ValueError, match="геометрия"):
        evidence.profiles(halves, [np.nan], ratio, masks)
    with pytest.raises(ValueError, match="маски"):
        evidence.profiles(halves, fraction, ratio, masks[0])
    with pytest.raises(ValueError, match="калибровки"):
        evidence.profiles(halves, fraction, ratio, masks, holdout=2)
