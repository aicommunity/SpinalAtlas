"""Единый байесовский декодер серий срезов одного животного.

Объединяет два режима в одной согласованной вероятностной модели (без трёх конфликтующих гипотез):
1. Режим порядка (`decode_order`): монотонный байесовский HMM по откалиброванным профилям сегментов (миелин, NeuN, котята);
   прямой-обратный алгоритм даёт точные маргинальные вероятности и 90 %-й доверительный интервал.
2. Режим физических расстояний (`decode_distance`): маргинализация неизвестного начала серии, общего продольного масштаба
   и региональной гибкости утолщений + сглаженные лог-кривые площадей белого и/или серого вещества (независимая центровка
   log(white) и log(gray) автоматически маргинализует сдвиг GM/WM у котят и общий масштаб животного; для NeuN используется
   площадь серого вещества). Разрывы > 8 мм не интерполируются и помечаются флагом gap/support=False.
"""
from __future__ import annotations

import json
import math
from dataclasses import dataclass
from functools import lru_cache

import numpy as np
from scipy.special import logsumexp

from .paths import resolve
from .segments import CAT

N_SEG = len(CAT)
K = np.arange(N_SEG, dtype=float)
ENOUGH = 10
MAX_GAP_MM = 8.0
MIN_SPAN_MM = 10.0


@dataclass(frozen=True)
class Observation:
    """Наблюдение одного среза в серии (от головы к хвосту)."""
    profile: np.ndarray               # (33,) нормированный профиль вероятностей C1..Co2
    gray_mm2: float | None = None     # площадь серого вещества, мм² (миелин и NeuN при известном масштабе)
    white_mm2: float | None = None    # площадь белого вещества, мм² (миелин при известном масштабе)
    stain: str = "myelin"
    age_group: str = ""
    age_days: int | None = None
    from_v4: bool = False


@lru_cache(maxsize=2)
def _model() -> dict:
    data = json.loads(resolve("pkg:sequence/model_v2.json").read_text(encoding="utf-8"))
    if data.get("levels") != list(CAT):
        raise ValueError("Несовместимая модель серии model_v2.json")
    return {
        "edges": np.asarray(data["edges_mm"], float),
        "centers": np.asarray(data["centers_mm"], float),
        "lengths": np.asarray(data["lengths_mm"], float),
        "grid": np.asarray(data["grid_mm"], float),
        "log_white": np.asarray(data["log_white_curve"], float),
        "log_gray": np.asarray(data["log_gray_curve"], float),
    }


def _norm_profile(p: np.ndarray | dict[str, float] | list[float]) -> np.ndarray:
    if isinstance(p, dict):
        arr = np.array([float(p.get(s, 0.0)) for s in CAT], dtype=float)
    else:
        arr = np.asarray(p, dtype=float)
        if arr.shape == (1, N_SEG):
            arr = arr[0]
    if arr.shape != (N_SEG,) or not np.isfinite(arr).all() or arr.min() < 0 or arr.sum() <= 0:
        raise ValueError("Некорректный профиль вероятностей сегментов")
    return arr / arr.sum()


def positions_to_profile(positions: dict[str, float]) -> np.ndarray:
    """Агрегирует вероятности позиций атласа (например L4_M) в 33-мерный профиль по сегментам."""
    agg = np.zeros(N_SEG, dtype=float)
    idx = {s: i for i, s in enumerate(CAT)}
    for pid, val in positions.items():
        seg = pid.split("_")[0]
        if seg in idx and math.isfinite(val) and val > 0:
            agg[idx[seg]] += float(val)
    if agg.sum() <= 0:
        raise ValueError("Пустой профиль позиций среза")
    return agg / agg.sum()


def extract_observation(result: dict, current_um_per_px: float | None = None, *, stain: str = "myelin", age_group: str = "") -> Observation | None:
    """Извлекает Observation из result.json (поддерживает v4, v1–v3, NeuN и котят)."""
    if not isinstance(result, dict):
        return None
    lev = result.get("level") or {}
    ev = result.get("series_evidence")
    res_note = lev.get("research")

    # 1. Профиль сегментов: приоритет у v4 (откаллиброванный), затем у series_evidence v2/v1, затем у level.positions/segments
    prof = None
    from_v4 = False
    if isinstance(res_note, dict) and res_note.get("version") == 4 and isinstance(res_note.get("profile"), dict):
        try:
            prof = _norm_profile(res_note["profile"])
            from_v4 = True
        except ValueError:
            prof = None
    if prof is None and isinstance(ev, dict):
        if ev.get("version") == 2 and ev.get("profile") is not None:
            try:
                prof = _norm_profile(ev["profile"])
            except ValueError:
                prof = None
        elif ev.get("version") == 1 and ev.get("base") is not None:
            try:
                # Старый series_evidence v1 (0.0.2) — берём сбалансированную смесь base и learned
                b = _norm_profile(ev["base"])
                lr = _norm_profile(ev["learned"]) if ev.get("learned") is not None else b
                prof = 0.7 * b + 0.3 * lr
            except ValueError:
                prof = None
    if prof is None:
        if isinstance(lev.get("positions"), dict) and lev["positions"]:
            try:
                prof = positions_to_profile(lev["positions"])
            except ValueError:
                prof = None
        elif isinstance(lev.get("segments"), dict) and lev["segments"]:
            try:
                prof = _norm_profile(lev["segments"])
            except ValueError:
                prof = None
    if prof is None:
        return None

    # 2. Физические площади (с пересчётом при изменении масштаба um_per_px после правки границ/масштаба)
    gray_mm2: float | None = None
    white_mm2: float | None = None
    if isinstance(ev, dict) and ev.get("gray_mm2"):
        factor = 1.0
        if current_um_per_px and current_um_per_px > 0 and ev.get("um_per_px") and float(ev["um_per_px"]) > 0:
            factor = (float(current_um_per_px) / float(ev["um_per_px"])) ** 2
        g = float(ev["gray_mm2"]) * factor
        if math.isfinite(g) and g > 0:
            gray_mm2 = g
        if ev.get("white_mm2") is not None:
            w = float(ev["white_mm2"]) * factor
            if math.isfinite(w) and w > 0:
                white_mm2 = w
    elif result.get("gray_mm2"):
        g = float(result["gray_mm2"])
        if math.isfinite(g) and g > 0:
            gray_mm2 = g
            if stain == "myelin" and result.get("fraction") and 0 < float(result["fraction"]) < 1:
                white_mm2 = g * (1.0 - float(result["fraction"])) / float(result["fraction"])

    age_days_val = None
    if isinstance(lev.get("age"), dict) and lev["age"].get("age_days") is not None:
        age_days_val = int(lev["age"]["age_days"])
    elif isinstance(ev, dict) and ev.get("age_days") is not None:
        age_days_val = int(ev["age_days"])
    return Observation(profile=prof, gray_mm2=gray_mm2, white_mm2=white_mm2, stain=stain, age_group=age_group, age_days=age_days_val, from_v4=from_v4)


def _forward_backward_viterbi(log_emit: np.ndarray, log_trans_steps: list[np.ndarray]) -> tuple[np.ndarray, np.ndarray]:
    """Точный прямой-обратный алгоритм + монотонный Витерби в лог-пространстве.

    Возвращает:
      path: (N,) оптимальная неубывающая траектория (MAP),
      post: (N, 33) точные апостериорные маргиналы P(s_t = k | все наблюдения).
    """
    n = len(log_emit)
    if n == 1:
        p = np.exp(log_emit[0] - logsumexp(log_emit[0]))
        return np.array([int(p.argmax())], dtype=int), p[None, :]

    # Forward
    alpha = np.empty((n, N_SEG), dtype=float)
    alpha[0] = log_emit[0]
    for t in range(1, n):
        alpha[t] = log_emit[t] + logsumexp(alpha[t - 1][:, None] + log_trans_steps[t - 1], axis=0)

    # Backward
    beta = np.zeros((n, N_SEG), dtype=float)
    for t in range(n - 2, -1, -1):
        beta[t] = logsumexp(log_trans_steps[t] + (log_emit[t + 1] + beta[t + 1])[None, :], axis=1)

    log_post = alpha + beta
    log_post -= logsumexp(log_post, axis=1, keepdims=True)
    post = np.exp(log_post)

    # Viterbi (монотонный MAP)
    dp = log_emit[0].copy()
    prev = np.zeros((n, N_SEG), dtype=np.int16)
    for t in range(1, n):
        cand = dp[:, None] + log_trans_steps[t - 1]
        prev[t] = cand.argmax(0)
        dp = log_emit[t] + cand.max(0)
    path = np.empty(n, dtype=int)
    path[-1] = int(dp.argmax())
    for t in range(n - 1, 0, -1):
        path[t - 1] = prev[t, path[t]]
    return path, post


def _credible_interval(post: np.ndarray, alpha: float = 0.10) -> tuple[int, int]:
    cdf = np.cumsum(post)
    lo = int(np.searchsorted(cdf, alpha / 2.0))
    hi = int(min(np.searchsorted(cdf, 1.0 - alpha / 2.0), N_SEG - 1))
    return lo, max(lo, hi)


def _format_rows(observations: list[Observation], path: np.ndarray, post: np.ndarray,
                 *, mode: str, support: np.ndarray, gap: np.ndarray, extra_warnings: list[list[str]]) -> list[dict]:
    out = []
    for i, obs in enumerate(observations):
        own_idx = int(obs.profile.argmax())
        joint_idx = int(path[i])
        p = post[i]
        lo, hi = _credible_interval(p, 0.10)
        mass1 = float(p[max(0, joint_idx - 1) : min(N_SEG, joint_idx + 2)].sum())
        warns = list(extra_warnings[i])
        if abs(own_idx - joint_idx) >= 3:
            warns.append(f"Совместная оценка ({CAT[joint_idx]}) сдвинута относительно одиночной ({CAT[own_idx]}) на {abs(own_idx - joint_idx)} сегм.")
        out.append({
            "mode": mode,
            "own": CAT[own_idx],
            "joint": CAT[joint_idx],
            "moved": abs(own_idx - joint_idx),
            "joint_probability": round(float(p[joint_idx]), 4),
            "mass_within_1": round(mass1, 4),
            "interval": [CAT[lo], CAT[hi]],
            "support": bool(support[i]),
            "gap": bool(gap[i]),
            "warnings": warns,
            "segments": {s: round(float(p[k]), 4) for k, s in enumerate(CAT)},
        })
    return out


def decode_order(observations: list[Observation], *, jump_penalty: float = 0.18) -> list[dict]:
    """Монотонный байесовский декодер без физических расстояний (работает для миелина, NeuN и котят)."""
    if not observations:
        return []
    n = len(observations)
    profiles = np.stack([_norm_profile(o.profile) for o in observations])
    # Мягкий пол вероятности предотвращает схлопывание при одном шумном срезе
    log_emit = np.log(np.clip(0.98 * profiles + 0.02 / N_SEG, 1e-12, 1.0))

    delta = K[None, :] - K[:, None]  # j - i
    # Неубывающие переходы с мягким штрафом за большие скачки
    log_t = np.where(delta < 0, -np.inf, -jump_penalty * np.maximum(0.0, delta - 1.0))
    log_t -= logsumexp(log_t, axis=1, keepdims=True)
    path, post = _forward_backward_viterbi(log_emit, [log_t] * (n - 1))

    support = np.full(n, n >= 3, dtype=bool)
    gap = np.zeros(n, dtype=bool)
    warns: list[list[str]] = [[] for _ in range(n)]
    if n < ENOUGH:
        for w in warns:
            w.append(f"В серии меньше {ENOUGH} срезов: порядок служит лишь ориентиром.")
    return _format_rows(observations, path, post, mode="order", support=support, gap=gap, extra_warnings=warns)


def _regional_warp(q_mm: np.ndarray, total_mm: float, flex: float) -> np.ndarray:
    """Мягкая региональная деформация продольной координаты (утолщения vs грудной отдел)."""
    if abs(flex) < 1e-9:
        return q_mm
    # Синусоидальная модуляция с нулевыми концами: flex > 0 сжимает грудной отдел и растягивает утолщения (и наоборот)
    u = np.clip(q_mm / max(total_mm, 1.0), 0.0, 1.0)
    return q_mm + flex * total_mm * 0.045 * np.sin(2.0 * np.pi * u)


def decode_distance(distances_mm: list[float], observations: list[Observation], *, age_group: str = "", age_days: int | None = None) -> list[dict]:
    """Единый байесовский декодер с физическими расстояниями (мм от головы к хвосту).

    Маргинализует начало серии, общий продольный масштаб и региональную гибкость утолщений,
    совмещая морфологические профили с лог-кривыми площадей белого и/или серого вещества.
    Поддерживает миелин, NeuN (только серое вещество) и котят (независимая центровка log(GM) и log(WM)).
    """
    n = len(observations)
    if n == 0:
        return []
    dist = np.asarray(distances_mm, dtype=float)
    if dist.shape != (n,) or not np.isfinite(dist).all() or np.any(dist < 0):
        raise ValueError("Расстояния должны быть конечными неотрицательными числами")
    x = np.round(dist - dist[0], 4)
    if n >= 2 and np.any(np.diff(x) < 1.0e-7):
        raise ValueError("Расстояния должны строго возрастать от головы к хвосту")
    if n < 2:
        rows = decode_order(observations)
        rows[0]["mode"] = "distance"
        rows[0]["support"] = False
        rows[0]["warnings"].append("Для привязки по расстояниям нужно минимум два среза.")
        return rows

    m = _model()
    edges, grid, log_white_ref, log_gray_ref = m["edges"], m["grid"], m["log_white"], m["log_gray"]
    total_mm = float(edges[-1])
    span = float(x[-1])

    profiles = np.stack([_norm_profile(o.profile) for o in observations])
    # Сглаженная лог-правдоподобность морфологии с ограничением выбросов на одиночном срезе
    smooth = np.exp(-0.5 * ((K[:, None] - K[None, :]) / 0.9) ** 2)
    smooth /= smooth.sum(1, keepdims=True)
    ll_morph = np.log(np.maximum(profiles @ smooth, 1.0e-6))
    ll_morph = np.maximum(ll_morph - ll_morph.max(1, keepdims=True), -5.0)

    # Доступные площади белого и серого вещества
    white_vals = np.array([o.white_mm2 if (o.white_mm2 is not None and o.white_mm2 > 0) else np.nan for o in observations], dtype=float)
    gray_vals = np.array([o.gray_mm2 if (o.gray_mm2 is not None and o.gray_mm2 > 0) else np.nan for o in observations], dtype=float)
    has_white = np.isfinite(white_vals)
    has_gray = np.isfinite(gray_vals)
    use_white = int(has_white.sum()) >= 2
    use_gray = int(has_gray.sum()) >= 2
    eff_age_days = age_days if age_days is not None else next((o.age_days for o in observations if o.age_days is not None), None)
    is_young = (eff_age_days is not None and eff_age_days < 180) or age_group == "young" or any(o.age_group == "young" for o in observations)
    is_neun = any(o.stain == "neun" for o in observations) and not use_white

    # Веса интегрирования вдоль расстояния (разрывы > 5 мм ограничиваются, чтобы одинокий далёкий срез не перевешивал)
    gaps = np.diff(x)
    capped = np.minimum(5.0, gaps)
    w_dist = np.r_[capped, 0.0] + np.r_[0.0, capped]
    w_dist = w_dist / max(float(w_dist.sum()), 1e-9)

    # Сетка гипотез (начало s0, продольный масштаб sc, региональная гибкость flex)
    starts_l, speeds_l, flex_l = [], [], []
    # У котят спинной мозг заметно короче взрослого атласа (в 1.5–3 раза) — расширяем сетку масштаба до 3.2x
    speed_grid = np.linspace(0.85, 3.20, 25) if is_young else np.linspace(0.68, 1.32, 13)
    flex_grid = (-1.0, 0.0, 1.0)
    for sc in speed_grid:
        residual = total_mm - sc * span
        if residual < -6.0:
            continue
        shifts = np.arange(-2.0, residual + 2.01, 2.0)
        for fl in flex_grid:
            starts_l.append(shifts)
            speeds_l.append(np.full(len(shifts), sc))
            flex_l.append(np.full(len(shifts), fl))

    ok_reg = bool(starts_l) and span >= 4.0
    if ok_reg:
        starts = np.concatenate(starts_l)
        speeds = np.concatenate(speeds_l)
        flexes = np.concatenate(flex_l)
        n_hyp = len(starts)
        ev = np.empty(n_hyp, dtype=float)
        levels = np.empty((n_hyp, n), dtype=np.uint8)

        # Шумовые масштабы в лог-пространстве площадей (у котят и NeuN допускаем больший разброс)
        sig_w = 0.14 if is_young else 0.075
        sig_g = 0.20 if (is_young or is_neun) else 0.15
        mix_w = 0.55 if is_young else 0.80
        mix_g = 0.65 if is_neun else (0.45 if is_young else 0.55)

        log_w_obs = np.log(np.where(has_white, white_vals, 1.0))
        log_g_obs = np.log(np.where(has_gray, gray_vals, 1.0))
        wt_w = np.where(has_white, w_dist, 0.0)
        wt_w = wt_w / max(float(wt_w.sum()), 1e-9) if use_white else wt_w
        wt_g = np.where(has_gray, w_dist, 0.0)
        wt_g = wt_g / max(float(wt_g.sum()), 1e-9) if use_gray else wt_g

        block = max(1, 200_000 // max(n, 1))
        idx_n = np.arange(n)
        for beg in range(0, n_hyp, block):
            sl = slice(beg, beg + block)
            q_lin = starts[sl, None] + speeds[sl, None] * x[None, :]
            # Региональная модуляция с сохранением монотонности
            q = np.array([_regional_warp(row, total_mm, float(fl)) for row, fl in zip(q_lin, flexes[sl])])
            lev_blk = np.clip(np.searchsorted(edges[1:-1], q), 0, N_SEG - 1).astype(np.uint8)
            levels[sl] = lev_blk
            score = np.sum(ll_morph[idx_n[None, :], lev_blk] * w_dist[None, :], axis=1)
            if use_white:
                ref_w = np.interp(q, grid, log_white_ref)
                # Независимая центровка log(white) маргинализует масштаб животного и сдвиг GM/WM
                u = log_w_obs[None, :] - ref_w
                u -= (u @ wt_w)[:, None]
                score -= mix_w * ((np.sqrt(1.0 + (u / sig_w) ** 2) - 1.0) @ wt_w)
            if use_gray:
                ref_g = np.interp(q, grid, log_gray_ref)
                u = log_g_obs[None, :] - ref_g
                u -= (u @ wt_g)[:, None]
                score -= mix_g * ((np.sqrt(1.0 + (u / sig_g) ** 2) - 1.0) @ wt_g)
            ev[sl] = score

        eff = min(24.0, max(2.0, span / 7.0), n / 1.8)
        if eff_age_days is not None and eff_age_days < 180:
            # Гладкий априор продольного масштаба по возрасту (P0 ≈ 2.45×, P14 ≈ 1.97×, P35 ≈ 1.53×, P90 ≈ 1.11×)
            sc_center = 1.0 + 1.45 * math.exp(-max(0, int(eff_age_days)) / 35.0)
            prior_sc = -0.5 * ((np.log(speeds) - math.log(sc_center)) / 0.32) ** 2
        else:
            prior_sc = -0.5 * ((np.log(speeds) - (np.log(1.6) if is_young else 0.0)) / (0.55 if is_young else 0.16)) ** 2
        prior_fl = -0.5 * (flexes / 1.2) ** 2
        log_votes = ev * eff + prior_sc + prior_fl
        votes = np.exp(log_votes - logsumexp(log_votes))
        expected_speed = float(np.sum(votes * speeds))
        marg = np.array([np.bincount(j, weights=votes, minlength=N_SEG) for j in levels.T])
        marg = np.clip(marg, 1e-6, 1.0)
        marg /= marg.sum(1, keepdims=True)
        # Не умножаем profiles повторно поверх marg (который уже интегрировал ll_morph): лишь мягко смешиваем на коротких сериях
        strength = float(np.clip((span - 4.0) / 18.0, 0.0, 1.0) * np.clip((n - 1) / 3.0, 0.0, 1.0))
        fused_log = (1.0 - strength) * np.log(np.clip(0.98 * profiles + 0.02 / N_SEG, 1e-9, 1.0)) + strength * np.log(marg)
    else:
        expected_speed = 1.0
        fused_log = np.log(np.clip(0.98 * profiles + 0.02 / N_SEG, 1e-9, 1.0))

    fused_log -= logsumexp(fused_log, axis=1, keepdims=True)

    # Переходы с учётом физического интервала и продольного масштаба (у котят сегменты короче взрослого атласа).
    # Через разрывы > MAX_GAP_MM ослабляем жёсткость перехода, чтобы пропуск не искажал соседние блоки.
    delta = K[None, :] - K[:, None]
    mean_len = float(np.median(m["lengths"])) / max(expected_speed, 0.5)
    trans_steps = []
    for g in gaps:
        exp_jump = max(1.0, g / max(mean_len * 0.55, 1.0))
        stiff = 0.25 if g > MAX_GAP_MM else 1.2
        pen = np.where(delta < 0, -np.inf, -stiff * np.maximum(0.0, delta - exp_jump) ** 2)
        pen -= logsumexp(pen, axis=1, keepdims=True)
        trans_steps.append(pen)

    path, post = _forward_backward_viterbi(fused_log, trans_steps)

    # Флаги разрывов и локальной опоры (ни один разрыв > 8 мм не маскируется)
    big_gap = gaps > MAX_GAP_MM
    gap_flag = np.zeros(n, dtype=bool)
    gap_flag[:-1] |= big_gap
    gap_flag[1:] |= big_gap

    support = np.zeros(n, dtype=bool)
    for i in range(n):
        near = np.abs(x - x[i]) <= 30.0
        local_span = float(x[near].max() - x[near].min()) if near.sum() >= 2 else 0.0
        support[i] = bool(ok_reg and not gap_flag[i] and near.sum() >= 3 and local_span >= MIN_SPAN_MM)

    warns: list[list[str]] = [[] for _ in range(n)]
    for i in range(n):
        if gap_flag[i]:
            warns[i].append(f"Рядом разрыв более {int(MAX_GAP_MM)} мм: промежуток не интерполировался.")
        elif not support[i]:
            warns[i].append("Слабая локальная опора по соседним измерениям (нужны минимум 3 среза на участке ≥ 10 мм).")
        if is_young:
            warns[i].append("Для котёнка продольный масштаб и сдвиг GM/WM оценены приближённо относительно взрослого атласа.")
        if is_neun:
            warns[i].append("Для окраски NeuN использована площадь серого вещества без контура белого вещества.")
        if not use_white and not use_gray:
            warns[i].append("Нет масштаба (мкм/пиксель) для площадей сечения: привязка только по форме и расстояниям.")
    return _format_rows(observations, path, post, mode="distance", support=support, gap=gap_flag, extra_warnings=warns)
