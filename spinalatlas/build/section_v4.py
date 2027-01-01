"""Детерминированная сборка и проверка ресурса `resources/section/v4.json` (иерархическая вероятностная модель v4).

python -m spinalatlas.build.section_v4 [--check]
Строит модель v4 исключительно из открытого банка `resources/evidence/donors.npz`:
- 16-мерная морфометрия рогов (без 19 нулевых колонок `atlas.npz`) с регуляризованной ковариацией;
- гладкая двухкомпонентная байесовская смесь (upper/lower/top thoracic MoE) по каноническим признакам `fraction=0.15` (только по атласу);
- 11 глобальных скалярных весов слияния, калиброванных по строгому leave-one-animal-out NLL на открытых субъектах (1, 3, 5).
Никаких пороговых каскадов и правил по отдельным сегментам.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

import cv2
import numpy as np
from scipy.optimize import minimize
from scipy.spatial.distance import cdist
from scipy.special import expit, logsumexp, softmax

from ..core import evidence, level, morphology
from ..core.paths import RESOURCES
from ..core.segments import CAT

OUT = RESOURCES / "section" / "v4.json"
OUT_GM = RESOURCES / "section" / "v4_gm.json"
DONORS = RESOURCES / "evidence" / "donors.npz"
N_SEG = len(CAT)
HOLDOUTS = (1, 3, 5)


def _load_donors(path: Path = DONORS) -> tuple[dict, str]:
    sha = hashlib.sha256(path.read_bytes()).hexdigest()
    with np.load(path, allow_pickle=False) as d:
        masks = np.unpackbits(d["masks"], axis=-1, count=morphology.SIDE).astype(bool)
        masks[:, 0] &= masks[:, 1]
        data = {
            "subject": d["subject"].astype(int),
            "label": d["label"].astype(int),
            "halves": np.unpackbits(d["halves"], axis=-1, count=level.W).astype(bool),
            "masks": masks,
            "fraction": d["fraction"].astype(float),
            "ratio": d["ratio"].astype(float),
        }
    return data, sha


def _fit_horn16(h16: np.ndarray, subjects: np.ndarray, labels: np.ndarray, shrink: float = 0.35) -> dict:
    at = subjects == 0
    x_at, y_at = h16[at], labels[at]
    mu = x_at.mean(0)
    sd = np.maximum(x_at.std(0), 1e-4)
    xs = (h16 - mu) / sd
    resids = [xs[labels == k] - xs[labels == k].mean(0) for k in range(N_SEG) if (labels == k).sum() > 1]
    r = np.vstack(resids)
    cov = (r.T @ r) / len(r)
    cov_s = (1.0 - shrink) * cov + shrink * np.diag(np.diag(cov)) + 0.05 * np.eye(h16.shape[1])
    chol = np.linalg.cholesky(np.linalg.inv(cov_s))
    return {
        "mu": mu.tolist(),
        "sd": sd.tolist(),
        "chol": chol.tolist(),
        "ref_x": xs[at].tolist(),
        "ref_y": y_at.astype(int).tolist(),
    }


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


def _fit_thoracic_moe(canon: np.ndarray, names: list[str], subjects: np.ndarray, labels: np.ndarray) -> dict:
    """Атласные (subject 0) параметры гладкой грудной смеси по каноническим признакам fraction=0.15."""
    at = subjects == 0
    x_at, y_at = canon[at], labels[at]
    mu = np.array([np.median(x_at[y_at == k], axis=0) for k in range(8, 21)])
    t_core = np.arange(10, 21, dtype=float)
    up_cols = [names.index(k) for k in ("height", "ht", "m_frac")]
    up_slope, up_inter = np.polyfit(t_core, mu[2:, up_cols], 1)
    dv_col, v2_col, h_col = (names.index(k) for k in ("d_v", "v2", "height"))
    return {
        "feature_names": ["height", "ht", "m_frac", "d_v", "v2"],
        "up_cols": up_cols,
        "up_slope": up_slope.tolist(),
        "up_inter": up_inter.tolist(),
        "dv_col": dv_col,
        "dv_t9": float(mu[8, dv_col]),
        "dv_t13": float(mu[12, dv_col]),
        "v2_col": v2_col,
        "v2_up": float(np.median(mu[3:7, v2_col])),
        "v2_lo": float(np.median(mu[9:12, v2_col])),
        "h_col": h_col,
        "h_top": float(np.median(mu[0:3, h_col])),
        "h_mid": float(np.median(mu[3:8, h_col])),
    }


def eval_thoracic_moe(canon: np.ndarray, tm: dict, *, gate_sharp: float, sigma_up: float, sigma_lo: float, floor: float = 0.025) -> np.ndarray:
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


def fuse_probabilities(ev_base: np.ndarray, ev_learn: np.ndarray, ll_h: np.ndarray, canon: np.ndarray, tm: dict, params: list[float] | np.ndarray) -> np.ndarray:
    w_rb, w_rl, w_rh, w_sb, w_sl, w_sh, w_st, gate_sharp, sig_up, sig_lo, temp = params
    ll_t = eval_thoracic_moe(canon, tm, gate_sharp=gate_sharp, sigma_up=sig_up, sigma_lo=sig_lo)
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


def _stress_deform(masks: np.ndarray, seed: int = 123, scale_pct: float = 0.20, asym: float = 0.15, tilt_deg: float = 10.0) -> np.ndarray:
    rng = np.random.default_rng(seed)
    out = np.zeros_like(masks)
    for i, pair in enumerate(masks):
        sx = 1.0 + rng.choice([-1, 1]) * scale_pct * rng.uniform(0.7, 1.0)
        sy = 1.0 + rng.choice([-1, 1]) * scale_pct * rng.uniform(0.7, 1.0)
        ang = rng.uniform(-tilt_deg, tilt_deg)
        mat = cv2.getRotationMatrix2D((80.0, 80.0), ang, 1.0)
        mat[0, :2] *= sx
        mat[1, :2] *= sy
        mat[0, 2] = 80.0 - (mat[0, 0] * 80.0 + mat[0, 1] * 80.0)
        mat[1, 2] = 80.0 - (mat[1, 0] * 80.0 + mat[1, 1] * 80.0)
        g = cv2.warpAffine(pair[0].astype(np.uint8), mat, (161, 161), flags=cv2.INTER_NEAREST) > 0
        c = cv2.warpAffine(pair[1].astype(np.uint8), mat, (161, 161), flags=cv2.INTER_NEAREST) > 0
        shift = int(round(rng.uniform(-asym, asym) * 14))
        if shift != 0:
            right = g[:, 80:].copy()
            r2 = np.roll(right, shift, axis=1)
            if shift > 0:
                r2[:, :shift] = right[:, :1]
            else:
                r2[:, shift:] = False
            g[:, 80:] = r2
        g &= c
        try:
            out[i], _ = evidence.features.normalize(g, c)
        except ValueError:
            out[i] = pair
    return out


def _metrics(probs: np.ndarray, truth: np.ndarray) -> dict:
    pred = probs.argmax(1)
    err = np.abs(pred - truth)
    thor = morphology.DEPT[truth] == 1
    cdf = np.cumsum(probs, axis=1)
    lo = (cdf < 0.05).sum(1)
    hi = np.minimum((cdf < 0.95).sum(1), N_SEG - 1)
    return {
        "n": int(len(truth)),
        "exact": round(float(np.mean(err == 0)), 4),
        "within_1": round(float(np.mean(err <= 1)), 4),
        "within_2": round(float(np.mean(err <= 2)), 4),
        "mae": round(float(np.mean(err)), 4),
        "region": round(float(np.mean(morphology.DEPT[pred] == morphology.DEPT[truth])), 4),
        "thoracic_within_1": round(float(np.mean(err[thor] <= 1)), 4) if thor.any() else None,
        "nll": round(float(-np.mean(np.log(np.clip(probs[np.arange(len(truth)), truth], 1e-9, 1.0)))), 4),
        "ci90_coverage": round(float(np.mean((truth >= lo) & (truth <= hi))), 4),
        "ci90_width": round(float(np.mean(hi - lo + 1)), 2),
    }


def _fit_fusion_params(train_folds: list[tuple], tm: dict) -> list[float]:
    """Регуляризованная калибровка 11 весов слияния с равным весом каждого животного."""
    x0 = np.array([0.9, 0.2, 0.2, 0.6, 0.2, 0.2, 1.0, 7.0, 1.25, 1.10, 1.0], dtype=float)
    bounds = [
        (0.1, 2.0), (0.0, 1.2), (0.15, 1.2), (0.1, 1.5), (0.0, 1.2), (0.05, 1.2), (0.3, 2.5),
        (2.0, 10.0), (0.9, 2.5), (0.9, 2.5), (0.90, 2.5),
    ]

    def objective(p: np.ndarray) -> float:
        losses = []
        for f in train_folds:
            pr = fuse_probabilities(f[3]["base"], f[3]["learned"], f[4], f[5], tm, p)
            y = f[6]
            losses.append(float(-np.mean(np.log(np.clip(pr[np.arange(len(y)), y], 1e-9, 1.0)))))
        reg = 0.12 * float(np.sum((p[:7] - x0[:7]) ** 2) + 0.5 * (p[10] - 1.0) ** 2)
        return float(np.mean(losses)) + reg

    res = minimize(objective, x0, bounds=bounds, method="L-BFGS-B")
    return [round(float(v), 6) for v in res.x]


def build(out: Path | None = OUT) -> dict:
    data, sha = _load_donors()
    subjects, labels = data["subject"], data["label"]
    h16_all = morphology.horn_features(data["masks"], active_only=True)
    canon_all, canon_names = morphology.canonical_descriptors(data["masks"], fraction=0.15, metric="l1")
    tm = _fit_thoracic_moe(canon_all, canon_names, subjects, labels)

    # Strict LOAO folds (holdout subjects 1, 3, 5)
    folds = []
    holdout_models: dict[str, dict] = {}
    for ho in HOLDOUTS:
        tr, te = subjects != ho, subjects == ho
        ev = evidence.profiles(data["halves"][te], data["fraction"][te], data["ratio"][te], data["masks"][te], holdout=ho)
        hm = _fit_horn16(h16_all[tr], subjects[tr], labels[tr])
        holdout_models[str(ho)] = hm
        ll_h = _horn16_ll(h16_all[te], hm)
        folds.append((ho, tr, te, ev, ll_h, canon_all[te], labels[te]))

    truth = np.concatenate([f[6] for f in folds])

    # Строгая вложенная кросс-валидация (nested LOAO): внешний субъект исключён и из подбора 11 весов слияния.
    nested_params: dict[int, list[float]] = {}
    probs_loao = []
    for i, f in enumerate(folds):
        ho = f[0]
        inner = [g for j, g in enumerate(folds) if j != i]
        p_fold = _fit_fusion_params(inner, tm)
        nested_params[ho] = p_fold
        probs_loao.append(fuse_probabilities(f[3]["base"], f[3]["learned"], f[4], f[5], tm, p_fold))

    overall = _metrics(np.vstack(probs_loao), truth)
    by_holdout = {str(f[0]): _metrics(p, f[6]) for f, p in zip(folds, probs_loao)}

    # Финальные продуктовые веса обучаются на всех 3 открытых LOAO-фолдах тем же регуляризованным критерием.
    params = _fit_fusion_params(folds, tm)

    # +20% deformation + asymmetry + tilt stress test on strict nested LOAO
    probs_stress = []
    for ho, _tr, te, _, _, _, _ in folds:
        dm = _stress_deform(data["masks"][te], seed=100 + ho)
        df = np.clip(dm[:, 0].sum((1, 2)) / np.maximum(dm[:, 1].sum((1, 2)), 1), 0.05, 0.7)
        rng = np.random.default_rng(200 + ho)
        dr = data["ratio"][te] * rng.uniform(0.85, 1.15, size=te.sum())
        ev_d = evidence.profiles(data["halves"][te], df, dr, dm, holdout=ho)
        ll_hd = _horn16_ll(morphology.horn_features(dm, active_only=True), holdout_models[str(ho)])
        cd, _ = morphology.canonical_descriptors(dm, fraction=0.15, metric="l1")
        probs_stress.append(fuse_probabilities(ev_d["base"], ev_d["learned"], ll_hd, cd, tm, nested_params[ho]))
    stress = _metrics(np.vstack(probs_stress), truth)

    # Продуктовая модель использует все открытые субъекты (0, 1, 3, 5 — включая SPARC CatSpine5)
    prod_horn = _fit_horn16(h16_all, subjects, labels)

    artifact = {
        "schema": 1,
        "version": 4,
        "levels": list(CAT),
        "donors_sha256": sha,
        "production_evidence_holdout": "all",
        "active_horn_names": list(morphology.ACTIVE_NAMES),
        "param_names": ["w_rb", "w_rl", "w_rh", "w_sb", "w_sl", "w_sh", "w_st", "gate_sharp", "sigma_up", "sigma_lo", "temp"],
        "params": params,
        "thoracic_moe": tm,
        "horn16": {"production": prod_horn, "holdout": holdout_models},
        "validation": {"protocol": "nested_loao", "loao": overall, "by_holdout": by_holdout, "stress_20pct": stress},
    }
    if out is not None:
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(artifact, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
    return artifact


def build_gm(out: Path | None = OUT_GM) -> dict:
    """Строит отдельный ресурс v4_gm.json (GM-only для NeuN), не меняя хэш миелинового v4.json."""
    data, sha = _load_donors()
    gm_only = _build_gm_only(data)
    artifact = {
        "schema": 1,
        "version": 4,
        "mode": "gm_only",
        "levels": list(CAT),
        "donors_sha256": sha,
        "gm_only": gm_only,
    }
    if out is not None:
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(artifact, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
    return artifact


def _balance_logw(subjects: np.ndarray, labels: np.ndarray) -> np.ndarray:
    keys, inv, cnt = np.unique(np.column_stack([subjects, labels]), axis=0, return_inverse=True, return_counts=True)
    animals = np.bincount(keys[:, 1], minlength=N_SEG)
    return -np.log(cnt[inv.ravel()]) - np.log(animals[labels])


def _fit_gm_morph23(f23: np.ndarray, subjects: np.ndarray, labels: np.ndarray, shrink: float = 0.35) -> dict:
    at = subjects == 0
    x_at, y_at = f23[at], labels[at]
    mu = x_at.mean(0)
    sd = np.maximum(x_at.std(0), 1e-4)
    xs = (f23 - mu) / sd
    resids = [xs[labels == k] - xs[labels == k].mean(0) for k in range(N_SEG) if (labels == k).sum() > 1]
    r = np.vstack(resids)
    cov = (r.T @ r) / len(r)
    cov_s = (1.0 - shrink) * cov + shrink * np.diag(np.diag(cov)) + 0.08 * np.eye(f23.shape[1])
    chol = np.linalg.cholesky(np.linalg.inv(cov_s))
    return {
        "mu": mu.tolist(),
        "sd": sd.tolist(),
        "chol": chol.tolist(),
        "ref_x": xs[at].tolist(),
        "ref_y": y_at.astype(int).tolist(),
    }


def fuse_gm_probabilities(p_at: np.ndarray, p_donor: np.ndarray, ll_m: np.ndarray, params: list[float] | np.ndarray) -> np.ndarray:
    w_d, w_m, temp = params
    w_a = max(0.20, 1.0 - w_d - w_m)
    log_p = w_a * np.log(np.clip(p_at, 1e-6, 1.0)) + w_d * np.log(np.clip(p_donor, 1e-6, 1.0)) + w_m * ll_m
    return softmax(log_p / temp, axis=1)


def _fit_gm_fusion_params(train_folds: list[tuple]) -> list[float]:
    x0 = np.array([0.25, 0.20, 1.0], dtype=float)
    bounds = [(0.05, 0.45), (0.05, 0.35), (0.95, 2.0)]

    def objective(p: np.ndarray) -> float:
        losses = []
        for f in train_folds:
            pr = fuse_gm_probabilities(f[1], f[2], f[3], p)
            y = f[4]
            losses.append(float(-np.mean(np.log(np.clip(pr[np.arange(len(y)), y], 1e-9, 1.0)))))
        reg = 0.20 * float(np.sum((p[:2] - x0[:2]) ** 2) + 0.4 * (p[2] - 1.0) ** 2)
        return float(np.mean(losses)) + reg

    res = minimize(objective, x0, bounds=bounds, method="L-BFGS-B")
    return [round(float(v), 6) for v in res.x]


def _build_gm_only(data: dict) -> dict:
    """Строит и калибрует GM-only подмодель v4 (для NeuN без контура белого вещества) по строгому nested LOAO."""
    subjects, labels = data["subject"], data["label"]
    halves = data["halves"]
    gm = data["masks"][:, 0]
    at_mask = subjects == 0

    f23_all = morphology.gm_only_features(gm)
    ref_all = [{"shape": h} for h in halves[:, 0]]
    q_all = [{"shape": h} for h in halves.reshape(-1, level.H, level.W)]
    d_iou_all = level.distance(q_all, ref_all, "iou_stretch").reshape(len(halves), 2, len(halves))

    tau_at, tau_donor, tau_morph = 0.075, 0.080, 12.0
    folds = []
    holdout_morph: dict[str, dict] = {}
    for ho in HOLDOUTS:
        tr, te = subjects != ho, subjects == ho
        da = d_iou_all[te][:, :, at_mask]
        med_at = np.maximum(np.median(da, axis=2, keepdims=True), 1e-8)
        p_at = softmax(-(da / med_at) / tau_at, axis=2).mean(axis=1) @ np.eye(N_SEG)[labels[at_mask]]
        lw = _balance_logw(subjects[tr], labels[tr])
        p_donor = softmax(lw[None, None, :] - (d_iou_all[te][:, :, tr] / med_at) / tau_donor, axis=2).mean(axis=1) @ np.eye(N_SEG)[labels[tr]]
        mm = _fit_gm_morph23(f23_all[tr], subjects[tr], labels[tr])
        holdout_morph[str(ho)] = mm
        ll_m = _horn16_ll(f23_all[te], mm, tau=tau_morph)
        folds.append((ho, p_at, p_donor, ll_m, labels[te]))

    truth = np.concatenate([f[4] for f in folds])
    probs_loao = []
    for i, f in enumerate(folds):
        inner = [g for j, g in enumerate(folds) if j != i]
        p_fold = _fit_gm_fusion_params(inner)
        probs_loao.append(fuse_gm_probabilities(f[1], f[2], f[3], p_fold))

    overall = _metrics(np.vstack(probs_loao), truth)
    by_holdout = {str(f[0]): _metrics(p, f[4]) for f, p in zip(folds, probs_loao)}
    params = _fit_gm_fusion_params(folds)
    prod_morph = _fit_gm_morph23(f23_all, subjects, labels)
    return {
        "feature_names": list(morphology.GM_ONLY_NAMES),
        "param_names": ["w_donor_iou", "w_morph", "temp"],
        "params": params,
        "tau_atlas": tau_at,
        "tau_donor": tau_donor,
        "tau_morph": tau_morph,
        "morph23": {"production": prod_morph, "holdout": holdout_morph},
        "validation": {"protocol": "nested_loao", "loao": overall, "by_holdout": by_holdout},
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="Проверить совпадение сохранённых v4.json и v4_gm.json с детерминированной сборкой")
    parser.add_argument("--out", type=Path, default=OUT)
    parser.add_argument("--out-gm", type=Path, default=OUT_GM)
    args = parser.parse_args()
    built = build(None if args.check else args.out)
    built_gm = build_gm(None if args.check else args.out_gm)
    if args.check:
        for path, expected, name in ((args.out, built, "v4.json"), (args.out_gm, built_gm, "v4_gm.json")):
            if not path.is_file():
                sys.exit(f"файл не найден: {path}")
            saved = json.loads(path.read_text(encoding="utf-8"))
            if saved != expected:
                sys.exit(f"{name} расходится с детерминированной сборкой: запустите python -m spinalatlas.build.section_v4")
        print("OK:", args.out, "LOAO:", built["validation"]["loao"], "| GM-only:", built_gm["gm_only"]["validation"]["loao"])
    else:
        print("Записано:", args.out, "и", args.out_gm, "LOAO:", built["validation"]["loao"], "GM-only:", built_gm["gm_only"]["validation"]["loao"])


if __name__ == "__main__":
    main()
