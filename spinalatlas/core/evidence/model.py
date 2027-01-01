"""Сравнение одного среза с атласом и с доступными срезами других животных."""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from functools import lru_cache
from itertools import product

import numpy as np
from scipy.spatial.distance import cdist
from scipy.special import logit, softmax

from .. import level
from ..paths import resolve
from .features import SIDE, describe

N_LEVELS = len(level.SEGMENTS)
N_ATLAS = 84
ATLAS = slice(-N_ATLAS, None)  # в банке после остальных животных идут 84 позиции атласа
CHUNK = 32


@dataclass(frozen=True)
class _Bank:
    weights: dict[str, float]
    temperature: float
    shapes: np.ndarray
    targets: np.ndarray
    prior: np.ndarray
    votes: np.ndarray
    descriptors: dict[str, np.ndarray]
    ratio: np.ndarray
    masks: np.ndarray


def _balance(subjects, labels):
    """Равные веса животных в каждом сегменте, затем одинаковый вклад их срезов."""
    keys, inverse, counts = np.unique(np.column_stack([subjects, labels]), axis=0, return_inverse=True, return_counts=True)
    animals = np.bincount(keys[:, 1], minlength=N_LEVELS)
    return -np.log(counts[inverse.ravel()]) - np.log(animals[labels])


@lru_cache(maxsize=6)
def _bank(holdout: int | str | None) -> _Bank:
    root = resolve("pkg:evidence")
    config = json.loads((root / "model.json").read_text(encoding="utf-8"))
    all_open = holdout == "all"
    if all_open:
        val_folds = [config["validation"][k] for k in sorted(config["validation"])]
        donors = sorted({0, *(int(d) for f in val_folds for d in f["donors"])})
        weight_keys = list(val_folds[0]["weights"])
        weights = {k: float(np.mean([f["weights"][k] for f in val_folds])) for k in weight_keys}
        temperature = float(config["production"]["temperature"])
        expected_total: int | None = None
    else:
        if holdout is not None and str(holdout) not in config["validation"]:
            raise ValueError("Для этого животного нет независимой калибровки")
        fold = config["validation"][str(config["production"]["holdout"] if holdout is None else holdout)]
        donors = list(fold["donors"])
        weights = fold["weights"]
        temperature = (config["production"] if holdout is None else fold)["temperature"]
        expected_total = int(fold["n"]) + N_ATLAS
    path = root / "donors.npz"
    if config["levels"] != list(level.SEGMENTS) or hashlib.sha256(path.read_bytes()).hexdigest() != config["sha256"]:
        raise ValueError("Нарушена целостность банка срезов для оценки сегмента")
    with np.load(path, allow_pickle=False) as data:
        take = np.isin(data["subject"], donors)
        subjects, labels = data["subject"][take], data["label"][take]
        halves = np.unpackbits(data["halves"][take], axis=-1, count=level.W).astype(bool)
        masks = np.unpackbits(data["masks"][take], axis=-1, count=SIDE).astype(bool)
        fraction, ratio = data["fraction"][take], data["ratio"][take]
    if ((expected_total is not None and len(labels) != expected_total) or len(labels) <= N_ATLAS
            or not np.all(subjects[ATLAS] == 0)
            or (not all_open and holdout in subjects.tolist())
            or not np.array_equal(np.unique(labels[ATLAS]), np.arange(N_LEVELS))):
        raise ValueError("Состав банка срезов не соответствует калибровке")
    # Обрабатываем эталоны по частям, не разворачивая все их маски в float64 одновременно.
    batches = []
    for i in range(0, len(labels), CHUNK):
        j = slice(i, i + CHUNK)
        batches.append(describe(halves[j], fraction[j], ratio[j], masks[j]))
    descriptors = {key: np.concatenate([v[key] for v in batches]) for key in batches[0]}
    targets = np.eye(N_LEVELS)[labels]
    # Для усреднения 480 вариантов атлас и остальные доноры имеют по одному голосу на уровень.
    counts = np.concatenate([np.bincount(y)[y] for y in (labels[:-N_ATLAS], labels[ATLAS])])
    return _Bank(weights, temperature, halves[ATLAS, 0], targets, _balance(subjects, labels),
                 targets / counts[:, None], descriptors, ratio, masks)


def _normalize(scores):
    total = scores.sum(1, keepdims=True)
    if not np.all(np.isfinite(total) & (total > 0)):
        raise ValueError("Не удалось сопоставить этот срез с эталонами")
    return scores / total


def _shape_prior(halves, bank, fraction_error):
    reference = [{"shape": v} for v in bank.shapes]
    query = [{"shape": v} for v in halves.reshape(-1, level.H, level.W)]
    distance = level.distance(query, reference, "iou_stretch")
    shape = (distance / np.maximum(np.median(distance, axis=1, keepdims=True), 1e-8)).astype(float)
    scores = -shape.reshape(len(halves), 2, N_ATLAS) / bank.temperature
    return softmax(scores - 0.5 * fraction_error[:, None, ATLAS], axis=2).mean(axis=1)


def _support(p):
    # Суммы весов в двух утолщениях, C4–T2 и L3–S2.
    return np.maximum(p[:, 3:10].sum(1), p[:, 23:30].sum(1))


def _mean480(bank, prior, distances, axis_error, fraction_error):
    """Среднее по фиксированной сетке весов и пяти способам соединения свидетельств."""
    atlas = prior @ bank.targets[ATLAS]
    corrected = _normalize(prior * np.exp(-0.5 * fraction_error[:, ATLAS])) @ bank.targets[ATLAS]
    support = _support(corrected)
    blur = (distances["blur1"] + distances["blur4"]) / 2
    profile = (distances["width"] + distances["quant"] + distances["curve"]) / 3
    total = np.zeros_like(atlas)
    count = 0
    for b, p, c, k, v in product((5, 10), (0, 2), (2, 4, 6), (1, 2), (0, 1.5)):
        estimate = -b * blur - p * profile - 0.5 * c * axis_error - 0.5 * k * fraction_error - v * distances["size"]
        vote = _normalize(np.exp(estimate) @ bank.votes)
        for alpha in (0.25, 0.5):
            mix = softmax((1 - alpha) * np.log(vote.clip(1e-100)) + alpha * np.log(atlas.clip(1e-100)), axis=1)
            strength = _support(mix)
            shared = (strength + support) / 2
            joint = np.maximum(*[np.sqrt(mix[:, j:j+7].sum(1) * corrected[:, j:j+7].sum(1)) for j in (3, 23)])
            factor = (1 + (shared >= 0.5).astype(int) + (shared >= 0.65) + (joint >= 0.5) + (strength * support >= 0.25))[:, None]
            total += mix * factor + corrected * (5 - factor)
            count += 5
    return total / count


def _evaluate(bank, halves, fraction, ratio, masks):
    query = describe(halves, fraction, ratio, masks)
    distances = {}
    penalty = np.zeros((len(halves), len(bank.targets)))
    for key, weight in bank.weights.items():
        raw = cdist(query[key], bank.descriptors[key])
        scale = np.median(raw[:, ATLAS], axis=1, keepdims=True)
        penalty += weight * np.log1p((raw / np.maximum(scale, 1e-6)) ** 2) / np.log(2)
        if key in ("blur1", "blur4", "width", "quant", "curve", "size"):
            distances[key] = raw / np.maximum(scale, 1e-8)
    learned = softmax(bank.prior - penalty, axis=1) @ bank.targets
    axis_error = (np.log(ratio[:, None] / bank.ratio[None, :]) / 0.1) ** 2
    fraction_error = ((logit(fraction[:, None]) - bank.descriptors["frac"].T) / 0.30) ** 2
    prior = _shape_prior(halves, bank, fraction_error)
    mean = _mean480(bank, prior, distances, axis_error, fraction_error)
    return mean, learned


def profiles(halves, fraction, ratio, masks, *, holdout: int | str | None = None) -> dict[str, np.ndarray]:
    """Профили для независимых строк. По умолчанию используется калибровка одиночных снимков.

    holdout=1|3|5 исключает целиком открытое животное для честной проверки;
    holdout="all" включает всех открытых доноров (в т.ч. SPARC CatSpine5) для продуктовой модели v4.
    Выбор калибровки не зависит от имени файла, реального уровня и соседних срезов.
    """
    halves, masks = np.asarray(halves), np.asarray(masks)
    fraction, ratio = np.asarray(fraction, float), np.asarray(ratio, float)
    n = fraction.size
    if (not n or fraction.shape != (n,) or ratio.shape != (n,) or halves.shape != (n, 2, level.H, level.W)
            or masks.shape != (n, 2, SIDE, SIDE) or halves.dtype != np.bool_ or masks.dtype != np.bool_):
        raise ValueError("Несовместимые маски или размеры измерений")
    if (not np.all((0 < fraction) & (fraction < 1)) or not np.all(np.isfinite(ratio) & (ratio > 0))
            or not halves.any((2, 3)).all() or not masks.any((2, 3)).all() or np.any(masks[:, 0] & ~masks[:, 1])):
        raise ValueError("Непригодная геометрия для оценки сегмента")
    bank = _bank(holdout)
    parts = []
    for i in range(0, n, CHUNK):
        j = slice(i, i + CHUNK)
        parts.append(_evaluate(bank, halves[j], fraction[j], ratio[j], masks[j]))
    mean, learned = (np.concatenate(blocks) for blocks in zip(*parts))
    for p in (mean, learned):
        if not np.isfinite(p).all() or np.any(p < 0) or not np.allclose(p.sum(1), 1):
            raise ValueError("Некорректный профиль весов сегментов")
    conflict = np.abs(mean.argmax(1) - learned.argmax(1)) >= 10
    base = np.where(conflict[:, None], learned, mean)
    best = base.argmax(1)
    mass = (base * (np.abs(np.arange(N_LEVELS) - best[:, None]) <= 1)).sum(1)
    return {"base": base, "learned": learned, "mean480": mean, "mass_1": mass}
