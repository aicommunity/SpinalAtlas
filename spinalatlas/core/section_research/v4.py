"""Версия 4 дополнительной оценки среза: регуляризованная иерархическая вероятностная модель.

Без пороговых каскадов и правил по отдельным сегментам:
- Stage 1: апостериорное распределение по отделам (C, T, L, S, Co) из evidence + 16 активных морфометрических признаков;
- Stage 2: посегментное распределение внутри отдела с гладкой двухкомпонентной грудной смесью по каноническим признакам (fraction=0.15);
- честная калибровка вероятностей, 90 %-й доверительный интервал и быстрая локальная проба чувствительности контура.
"""
from __future__ import annotations

import hashlib
import json
from functools import lru_cache

import numpy as np
from scipy.spatial.distance import cdist
from scipy.special import expit, logsumexp, softmax

from .. import level, morphology
from ..paths import resolve
from ..segments import CAT

VERSION = 4
N_SEG = len(CAT)
N_REG = len(morphology.REGIONS)


@lru_cache(maxsize=2)
def _load() -> dict:
    path = resolve("pkg:section/v4.json")
    data = json.loads(path.read_text(encoding="utf-8"))
    if data.get("version") != VERSION or data.get("levels") != list(CAT):
        raise ValueError("Несовместимая модель v4")
    donors = resolve("pkg:evidence/donors.npz")
    if hashlib.sha256(donors.read_bytes()).hexdigest() != data.get("donors_sha256"):
        raise ValueError("Нарушена целостность модели v4 относительно банка доноров")
    return data


@lru_cache(maxsize=2)
def _load_gm() -> dict:
    path = resolve("pkg:section/v4_gm.json")
    data = json.loads(path.read_text(encoding="utf-8"))
    if data.get("version") != VERSION or data.get("mode") != "gm_only" or data.get("levels") != list(CAT):
        raise ValueError("Несовместимая GM-only модель v4")
    donors = resolve("pkg:evidence/donors.npz")
    if hashlib.sha256(donors.read_bytes()).hexdigest() != data.get("donors_sha256"):
        raise ValueError("Нарушена целостность GM-only модели v4 относительно банка доноров")
    return data


def _validate_inputs(pairs: np.ndarray, base: np.ndarray, learned: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    m = morphology.validate_masks(pairs)
    b = np.asarray(base, dtype=float)
    lr = np.asarray(learned, dtype=float)
    for arr in (b, lr):
        if arr.ndim == 1 and arr.shape == (N_SEG,):
            arr = arr[None]
        if arr.shape != (len(m), N_SEG) or not np.isfinite(arr).all() or arr.min() < 0 or not np.allclose(arr.sum(1), 1.0, rtol=1e-5, atol=1e-6):
            raise ValueError("Ожидается нормированный профиль вероятностей по 33 сегментам")
    if b.ndim == 1:
        b = b[None]
    if lr.ndim == 1:
        lr = lr[None]
    return m, b / b.sum(1, keepdims=True), lr / lr.sum(1, keepdims=True)


def _horn16_ll(h16: np.ndarray, model: dict, tau: float = 10.0) -> np.ndarray:
    mu = np.asarray(model["mu"], float)
    sd = np.asarray(model["sd"], float)
    chol = np.asarray(model["chol"], float)
    ref_x = np.asarray(model["ref_x"], float)
    ref_y = np.asarray(model["ref_y"], int)
    xs = (h16 - mu) / sd
    d2 = cdist(xs @ chol, ref_x @ chol, metric="sqeuclidean")
    out = np.zeros((len(h16), N_SEG))
    for k in range(N_SEG):
        idx = ref_y == k
        out[:, k] = logsumexp(-0.5 * d2[:, idx] / tau, axis=1) - np.log(idx.sum())
    return out - logsumexp(out, axis=1, keepdims=True)


def _thoracic_moe_ll(canon: np.ndarray, tm: dict, *, gate_sharp: float, sigma_up: float, sigma_lo: float, floor: float = 0.025) -> np.ndarray:
    up_slope = np.asarray(tm["up_slope"], float)
    up_inter = np.asarray(tm["up_inter"], float)
    up_vals = (canon[:, tm["up_cols"]] - up_inter[None, :]) / up_slope[None, :]
    z_up = 13.0 + 0.58 * (np.clip(up_vals, 9.0, 19.0).mean(axis=1) - 13.0)
    dv = canon[:, tm["dv_col"]]
    dv_norm = (dv - tm["dv_t9"]) / max(tm["dv_t13"] - tm["dv_t9"], 1e-4)
    z_lo = 16.0 + np.clip(dv_norm, -0.4, 1.35) * 3.4

    v2 = canon[:, tm["v2_col"]]
    v2_s = (v2 - tm["v2_lo"]) / max(tm["v2_up"] - tm["v2_lo"], 1e-4)
    p_upper = expit(gate_sharp * ((v2_s - 0.58) - 0.42 * np.maximum(dv_norm - 0.35, 0.0)))

    h = canon[:, tm["h_col"]]
    h_s = (h - tm["h_mid"]) / max(tm["h_top"] - tm["h_mid"], 1e-4)
    p_top = expit(5.0 * (h_s - 0.72)) * 0.70

    ks = np.arange(8, 21, dtype=float)[None, :]
    g_up = softmax(-0.5 * ((ks - z_up[:, None]) / sigma_up) ** 2, axis=1)
    g_lo = softmax(-0.5 * ((ks - z_lo[:, None]) / sigma_lo) ** 2, axis=1)
    g_top = softmax(-0.5 * ((ks - 9.5) / 1.0) ** 2, axis=1)
    mix = (1.0 - p_top[:, None]) * (p_upper[:, None] * g_up + (1.0 - p_upper[:, None]) * g_lo) + p_top[:, None] * g_top
    mix = (1.0 - floor) * mix + floor / 13.0
    return np.log(np.clip(mix, 1e-9, 1.0))


def _fuse(ev_base: np.ndarray, ev_learn: np.ndarray, ll_h: np.ndarray, canon: np.ndarray, tm: dict, params: list[float]) -> np.ndarray:
    w_rb, w_rl, w_rh, w_sb, w_sl, w_sh, w_st, gate_sharp, sig_up, sig_lo, temp = params
    ll_t = _thoracic_moe_ll(canon, tm, gate_sharp=gate_sharp, sigma_up=sig_up, sigma_lo=sig_lo)
    reg_b = np.stack([ev_base[:, lo:hi].sum(1) for lo, hi in morphology.REG_SLICES], axis=1)
    reg_l = np.stack([ev_learn[:, lo:hi].sum(1) for lo, hi in morphology.REG_SLICES], axis=1)
    p_h = np.exp(ll_h)
    reg_h = np.stack([p_h[:, lo:hi].sum(1) for lo, hi in morphology.REG_SLICES], axis=1)
    log_reg = (w_rb * np.log(np.clip(reg_b, 1e-6, 1.0))
               + w_rl * np.log(np.clip(reg_l, 1e-6, 1.0))
               + w_rh * np.log(np.clip(reg_h, 1e-6, 1.0)))
    log_reg -= logsumexp(log_reg, axis=1, keepdims=True)

    log_b = np.log(np.clip(ev_base, 1e-6, 1.0))
    log_l = np.log(np.clip(ev_learn, 1e-6, 1.0))
    out = np.empty_like(log_b)
    for r, (lo, hi) in enumerate(morphology.REG_SLICES):
        sub = w_sb * log_b[:, lo:hi] + w_sl * log_l[:, lo:hi] + w_sh * ll_h[:, lo:hi]
        if r == 1:
            sub = 0.20 * sub + w_st * ll_t
        sub = sub - logsumexp(sub, axis=1, keepdims=True)
        out[:, lo:hi] = sub + log_reg[:, r : r + 1]
    return softmax(out / temp, axis=1)


def _alternative(probs: np.ndarray, best: np.ndarray) -> np.ndarray:
    """Вторая конкурирующая мода (>= 20 % массы в окне ±1 и отстоит минимум на 2 сегмента)."""
    ks = np.arange(N_SEG)
    alt = best.copy()
    for i, (p, b) in enumerate(zip(probs, best)):
        far = np.abs(ks - b) >= 2
        if not far.any():
            continue
        # Считаем локальную массу окна ±1 для каждого удалённого сегмента
        cand_idx = np.flatnonzero(far)
        best_c, best_mass = int(b), 0.0
        for c in cand_idx:
            m = float(p[(np.abs(ks - c) <= 1) & far].sum())
            if m > best_mass:
                best_mass, best_c = m, int(c)
        if best_mass >= 0.20:
            alt[i] = best_c
    return alt


def predict(pairs: np.ndarray, base: np.ndarray, learned: np.ndarray, *, holdout: int | None = None) -> dict[str, np.ndarray]:
    """Иерархическая вероятностная оценка v4 для независимых срезов [n, 2, 161, 161]."""
    masks, b, lr = _validate_inputs(pairs, base, learned)
    cfg = _load()
    if holdout is not None:
        key = str(holdout)
        if key not in cfg["horn16"]["holdout"]:
            raise ValueError(f"Для животного {holdout} нет независимой модели v4")
        hm = cfg["horn16"]["holdout"][key]
    else:
        hm = cfg["horn16"]["production"]

    h16 = morphology.horn_features(masks, active_only=True)
    canon, _ = morphology.canonical_descriptors(masks, fraction=0.15, metric="l1")
    ll_h = _horn16_ll(h16, hm)
    probs = _fuse(b, lr, ll_h, canon, cfg["thoracic_moe"], cfg["params"])

    seg = probs.argmax(1)
    reg_w = np.stack([probs[:, lo:hi].sum(1) for lo, hi in morphology.REG_SLICES], axis=1)
    reg = morphology.DEPT[seg]
    ks = np.arange(N_SEG)
    mass1 = (probs * (np.abs(ks[None, :] - seg[:, None]) <= 1)).sum(1)
    cdf = np.cumsum(probs, axis=1)
    lo = (cdf < 0.05).sum(1)
    hi = np.minimum((cdf < 0.95).sum(1), N_SEG - 1)
    interval = np.column_stack([lo, hi])
    ent = -(reg_w * np.log(np.clip(reg_w, 1e-12, 1.0))).sum(1) / np.log(N_REG)
    alt = _alternative(probs, seg)
    return {
        "probs": probs,
        "region_weights": reg_w,
        "segment": seg,
        "region": reg,
        "mass_within_1": mass1,
        "interval": interval,
        "entropy": ent,
        "alternative": alt,
    }


def sensitivity(pairs: np.ndarray, base: np.ndarray, learned: np.ndarray, result_seg: int, *, holdout: int | None = None) -> list[str]:
    """Быстрая локальная проба чувствительности к сдвигу границ на 1 px при фиксированных base/learned."""
    shifted: list[str] = []
    for name, probe in morphology.local_probes(pairs):
        try:
            cand = int(predict(probe, base, learned, holdout=holdout)["segment"][0])
        except (ValueError, ArithmeticError, np.linalg.LinAlgError):
            shifted.append(name + "_invalid")
            continue
        if abs(cand - result_seg) > 1:
            shifted.append(name)
    return shifted


@lru_cache(maxsize=2)
def _donors_gm() -> tuple[np.ndarray, np.ndarray, list[dict]]:
    """Кэш открытых половинок серого вещества из donors.npz для GM-only v4 (NeuN)."""
    donors = resolve("pkg:evidence/donors.npz")
    with np.load(donors, allow_pickle=False) as d:
        subjects = d["subject"].astype(int)
        labels = d["label"].astype(int)
        halves = np.unpackbits(d["halves"], axis=-1, count=level.W).astype(bool)
    refs = [{"shape": h} for h in halves[:, 0]]
    return subjects, labels, refs


def _balance_logw(subjects: np.ndarray, labels: np.ndarray) -> np.ndarray:
    keys, inv, cnt = np.unique(np.column_stack([subjects, labels]), axis=0, return_inverse=True, return_counts=True)
    animals = np.bincount(keys[:, 1], minlength=N_SEG)
    return -np.log(cnt[inv.ravel()]) - np.log(animals[labels])


def predict_gm(halves: np.ndarray, gm_masks: np.ndarray, *, holdout: int | None = None) -> dict[str, np.ndarray]:
    """GM-only вероятностная оценка v4 для NeuN (без внешнего контура среза).

    halves: булев массив [n, 2, level.H, level.W] (левая и правая половинки серого вещества);
    gm_masks: булев массив [n, H, W] (целая маска серого вещества, дорсально вверх).
    """
    h_arr = np.asarray(halves)
    if h_arr.ndim == 3 and h_arr.shape == (2, level.H, level.W):
        h_arr = h_arr[None]
    if h_arr.ndim != 4 or h_arr.shape[1:] != (2, level.H, level.W) or len(h_arr) == 0:
        raise ValueError(f"Ожидается булев массив половинок серого вещества [n, 2, {level.H}, {level.W}]")
    h_arr = h_arr > 0
    g_arr = np.asarray(gm_masks)
    if g_arr.ndim == 2:
        g_arr = g_arr[None]
    if g_arr.ndim != 3 or len(g_arr) != len(h_arr):
        raise ValueError("Ожидается массив масок серого вещества [n, H, W], совпадающий по длине с halves")

    cfg = _load_gm()
    gm_cfg = cfg.get("gm_only")
    if not isinstance(gm_cfg, dict):
        raise ValueError("В модели v4_gm.json отсутствует блок gm_only")
    if holdout is not None:
        key = str(holdout)
        if key not in gm_cfg["morph23"]["holdout"]:
            raise ValueError(f"Для животного {holdout} нет независимой GM-only модели v4")
        mm = gm_cfg["morph23"]["holdout"][key]
    else:
        mm = gm_cfg["morph23"]["production"]

    subjects, labels, refs = _donors_gm()
    at_mask = subjects == 0
    keep = np.ones(len(subjects), dtype=bool) if holdout is None else (subjects != int(holdout))
    keep_idx = np.flatnonzero(keep)
    at_in_keep = subjects[keep_idx] == 0

    q_list = [{"shape": s} for s in h_arr.reshape(-1, level.H, level.W)]
    ref_keep = [refs[i] for i in keep_idx]
    d_all = level.distance(q_list, ref_keep, "iou_stretch").reshape(len(h_arr), 2, len(keep_idx))
    da = d_all[:, :, at_in_keep]
    med_at = np.maximum(np.median(da, axis=2, keepdims=True), 1e-8)

    tau_at = float(gm_cfg["tau_atlas"])
    tau_donor = float(gm_cfg["tau_donor"])
    tau_morph = float(gm_cfg["tau_morph"])
    p_at = softmax(-(da / med_at) / tau_at, axis=2).mean(axis=1) @ np.eye(N_SEG)[labels[at_mask]]
    lw = _balance_logw(subjects[keep_idx], labels[keep_idx])
    p_donor = softmax(lw[None, None, :] - (d_all / med_at) / tau_donor, axis=2).mean(axis=1) @ np.eye(N_SEG)[labels[keep_idx]]

    f23 = morphology.gm_only_features(g_arr)
    ll_m = _horn16_ll(f23, mm, tau=tau_morph)

    w_d, w_m, temp = gm_cfg["params"]
    w_a = max(0.20, 1.0 - w_d - w_m)
    log_p = w_a * np.log(np.clip(p_at, 1e-6, 1.0)) + w_d * np.log(np.clip(p_donor, 1e-6, 1.0)) + w_m * ll_m
    probs = softmax(log_p / temp, axis=1)

    seg = probs.argmax(1)
    reg_w = np.stack([probs[:, lo:hi].sum(1) for lo, hi in morphology.REG_SLICES], axis=1)
    reg = morphology.DEPT[seg]
    ks = np.arange(N_SEG)
    mass1 = (probs * (np.abs(ks[None, :] - seg[:, None]) <= 1)).sum(1)
    cdf = np.cumsum(probs, axis=1)
    lo = (cdf < 0.05).sum(1)
    hi = np.minimum((cdf < 0.95).sum(1), N_SEG - 1)
    interval = np.column_stack([lo, hi])
    ent = -(reg_w * np.log(np.clip(reg_w, 1e-12, 1.0))).sum(1) / np.log(N_REG)
    alt = _alternative(probs, seg)
    return {
        "probs": probs,
        "region_weights": reg_w,
        "segment": seg,
        "region": reg,
        "mass_within_1": mass1,
        "interval": interval,
        "entropy": ent,
        "alternative": alt,
    }
