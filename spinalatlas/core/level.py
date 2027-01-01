"""Уровень среза: сравнение половины серого вещества с 84 позициями атласа.

Все формы приводятся к одному кадру: канал в точке (CX, CY), срединная линия справа, дорсальная сторона сверху.
"""
from __future__ import annotations

import json
from collections import Counter

import cv2
import numpy as np

from .atlas import SEGMENTS
from .paths import resolve

W, H, CX, CY = 120, 150, 115, 75
SCALE = {"cord": 60.0, "shape": 35.0}  # корень из площади половины среза / серого вещества в кадре, px
SHIFTS = range(-12, 13, 2)
STRETCH = [(x, y) for x in (0.85, 1, 1.18) for y in (0.90, 1, 1.11)]  # насколько форма атласа может быть у другого животного уже, шире, ниже, выше
PULL = 0.02  # цена растяжения по каждому направлению
Z = 8


def _hu(top: np.ndarray, bottom: np.ndarray) -> np.ndarray:
    out = []
    for part in (top, bottom):
        h = cv2.HuMoments(cv2.moments(part.astype(np.uint8), True)).ravel()
        out.append(np.sign(h) * np.log10(np.abs(h) + 1e-30))
    return np.array(out)


def _to_frame(big: np.ndarray) -> np.ndarray:
    """Уменьшение маски без смещения границы: пиксель занят, если занята хотя бы половина его площади."""
    return cv2.resize(big.astype(np.float32), (W, H), interpolation=cv2.INTER_AREA) >= 0.5


def _features(gm_area: float, cord_area: float, draw) -> dict:
    """draw(масштаб) возвращает маску серого вещества в общем кадре, увеличенном в Z раз."""
    if gm_area <= 0 or cord_area <= 0:
        empty = np.zeros((H, W), bool)
        return {"fraction": np.nan, "cord": empty, "shape": empty, "hu": np.zeros((2, 7), float)}
    big = {k: draw(Z * v / np.sqrt(cord_area if k == "cord" else gm_area)) for k, v in SCALE.items()}
    return {"fraction": gm_area / cord_area,
            "cord": _to_frame(big["cord"]), "shape": _to_frame(big["shape"]),
            "hu": _hu(big["shape"][:Z * CY], big["shape"][Z * CY:])}


def from_polygon(gm, cord_area: float | None = None) -> dict:
    """Без площади среза признаки с масштабом по срезу не имеют смысла и равны nan."""
    def draw(s):
        m = np.zeros((H * Z, W * Z), np.uint8)
        xy = np.array(gm.exterior.coords)
        cv2.fillPoly(m, [np.round(np.c_[CX * Z - s * xy[:, 0], CY * Z - s * xy[:, 1]]).astype(np.int32)], 1)
        return m
    if cord_area is None:
        return _features(gm.area, gm.area, draw) | {"fraction": np.nan, "cord": np.full((H, W), np.nan)}
    return _features(gm.area, cord_area, draw)


def from_atlas(pos: dict) -> dict:
    return from_polygon(pos["gray_matter"], pos["cord"].area)


def from_masks(gm: np.ndarray, cord: np.ndarray, canal: tuple[float, float], side: str) -> dict:
    x, y = canal
    if side == "right":
        gm, cord, x = gm[:, ::-1], cord[:, ::-1], gm.shape[1] - 1 - x
    mid = int(round(x))
    half, whole = gm[:, :mid].copy(), cord[:, :mid]

    def draw(s):
        t = np.float32([[s, 0, CX * Z - s * mid], [0, s, CY * Z - s * y]])
        return cv2.warpAffine(half, t, (W * Z, H * Z), flags=cv2.INTER_NEAREST)
    return _features(float(half.sum()), float(whole.sum()), draw)


def _shift_y(arr: np.ndarray, dy: int) -> np.ndarray:
    """Вертикальный сдвиг по оси 1 с заполнением нулями без циклического переноса."""
    if dy == 0:
        return arr
    out = np.zeros_like(arr)
    if dy > 0:
        out[:, dy:] = arr[:, :-dy]
    else:
        out[:, :dy] = arr[:, -dy:]
    return out


def _iou_distance(a: np.ndarray, b: np.ndarray) -> np.ndarray:
    fa = a.reshape(len(a), -1).astype(np.float32)
    sa = fa.sum(1)[:, None]
    best = np.zeros((len(a), len(b)), np.float32)
    for dy in SHIFTS:
        fb = _shift_y(b, dy).reshape(len(b), -1).astype(np.float32)
        inter = fa @ fb.T
        denom = sa + fb.sum(1)[None] - inter
        best = np.maximum(best, np.where(denom > 0, inter / np.maximum(denom, 1e-12), 0.0))
    return 1 - best


def _stretch_distance(a: np.ndarray, b: np.ndarray) -> np.ndarray:
    """То же, что _iou_distance, но форма b подгоняется по ширине и высоте: животные одного вида различаются пропорциями."""
    moved = np.stack([_shift_y(a, -dy) for dy in SHIFTS]).reshape(len(SHIFTS) * len(a), -1).astype(np.float32)  # сдвигать дешевле a, чем каждую форму b
    own, out = moved.sum(1)[:, None], np.full((len(a), len(b)), np.inf, np.float32)
    for x, y in STRETCH:
        m = np.float32([[x, 0, CX * (1 - x)], [0, y, CY * (1 - y)]])
        q = b if x == y == 1 else np.stack([cv2.warpAffine(v.astype(np.uint8), m, (W, H), flags=cv2.INTER_NEAREST) for v in b])
        q = q.reshape(len(b), -1).astype(np.float32)
        both = moved @ q.T
        denom = own + q.sum(1)[None] - both
        iou = np.where(denom > 0, both / np.maximum(denom, 1e-12), 0.0)
        d = (1 - iou).reshape(len(SHIFTS), len(a), len(b)).min(0)
        out = np.minimum(out, d + PULL * ((x != 1) + (y != 1)))
    return out


def distance(a: list[dict], b: list[dict], metric: str) -> np.ndarray:
    """metric: iou_cord (масштаб по срезу), iou_shape (только форма), iou_stretch (форма с точностью до пропорций),
    hu (мера I1, как у Ляховецкого, 2025)."""
    if metric == "iou_stretch":
        return _stretch_distance(np.stack([x["shape"] for x in a]), np.stack([x["shape"] for x in b]))
    if metric.startswith("iou_"):
        k = metric[4:]
        return _iou_distance(np.stack([x[k] for x in a]), np.stack([x[k] for x in b]))
    if metric == "hu":
        def inv(q):
            h = np.stack([x["hu"] for x in q]).astype(float)
            return np.divide(1.0, h, out=np.zeros_like(h), where=h != 0)
        ia, ib = inv(a), inv(b)
        return np.abs(ia[:, None] - ib[None]).sum(-1).mean(-1)
    raise ValueError(f"неизвестная мера: {metric}")


def self_check(feats: dict[str, dict], metric: str) -> dict:
    """Попадает ли ближайшая чужая позиция в тот же или соседний сегмент. Одно животное, оценка завышена."""
    ids = list(feats)
    seg = np.array([SEGMENTS.index(i.split("_")[0]) for i in ids])
    d = distance(list(feats.values()), list(feats.values()), metric)
    np.fill_diagonal(d, np.inf)
    e = np.abs(seg[d.argmin(1)] - seg)
    return {"same_segment": float((e == 0).mean()), "within_1": float((e <= 1).mean())}


SHAPE_METRICS = ("iou_shape", "hu")  # есть и у срезов без площади всего среза


def scores(query: dict, ref: list[dict], metrics: tuple[str, ...]) -> np.ndarray:
    """Среднее расстояние до каждой позиции; каждая мера делится на свою медиану по атласу."""
    d = [distance([query], ref, m)[0] for m in metrics]
    return np.mean([v / m if (m := float(np.median(v))) > 0 else v for v in d], axis=0)


def segment_prior(ids: list[str]) -> np.ndarray:
    """Равный априорный вес каждого сегмента независимо от числа его позиций (2 или 3) в атласе."""
    segs = [i.split("_")[0] for i in ids]
    counts = Counter(segs)
    w = np.array([1.0 / counts[s] for s in segs], float)
    return w / w.sum()


def probabilities(score: np.ndarray, temperature: float, prior: np.ndarray | None = None) -> np.ndarray:
    p = np.exp(-(score - score.min()) / temperature)
    if prior is not None:
        p = p * np.asarray(prior, float)
    total = float(p.sum())
    return p / total if total > 0 else np.full_like(p, 1.0 / len(p))


def fuse_sides(by_side: dict[str, np.ndarray], allowed: np.ndarray, min_dist: dict[str, float] | None = None) -> tuple[np.ndarray, dict[str, float]]:
    """Логарифмическое объединение левой и правой половин с ослаблением веса повреждённой половины."""
    keys = list(by_side)
    if len(keys) == 1:
        return by_side[keys[0]].copy(), {keys[0]: 1.0}
    if min_dist and all(np.isfinite(min_dist.get(k, np.nan)) for k in keys):
        best_d = min(min_dist[k] for k in keys)
        raw = {k: float(np.exp(-max(0.0, min_dist[k] - best_d) / 0.12)) for k in keys}
        tot = sum(raw.values())
        clipped = {k: float(np.clip(v / tot, 0.15, 0.85)) for k, v in raw.items()}
        ctot = sum(clipped.values())
        weights = {k: v / ctot for k, v in clipped.items()}
    else:
        weights = {k: 1.0 / len(keys) for k in keys}
    tiny = np.finfo(float).tiny
    log_p = sum(weights[k] * np.log(np.maximum(by_side[k][allowed], tiny)) for k in keys)
    log_p = log_p - float(np.max(log_p))
    q = np.exp(log_p)
    q /= float(q.sum())
    out = np.zeros_like(by_side[keys[0]], dtype=float)
    out[allowed] = np.maximum(q, tiny)
    return out, weights


def bilateral_agreement(by_side: dict[str, np.ndarray], ids: list[str], weights: dict[str, float]) -> dict:
    """Согласие левой и правой половин: перекрытие распределений Бхаттачарии и расхождение в сегментах."""
    segs = {k: by_segment(v, ids) for k, v in by_side.items()}
    order = list(next(iter(segs.values())))
    if "left" in segs and "right" in segs:
        overlap = float(sum(np.sqrt(max(0.0, segs["left"][s]) * max(0.0, segs["right"][s])) for s in order))
        best_l = max(segs["left"], key=segs["left"].get)
        best_r = max(segs["right"], key=segs["right"].get)
        gap = abs(order.index(best_l) - order.index(best_r))
    else:
        overlap, gap = 1.0, 0
    return {"overlap": round(overlap, 4), "side_gap": int(gap), "weights": {k: round(float(v), 3) for k, v in weights.items()}}


def calibrate(queries: list[dict], truth: list[str], ref: dict[str, dict], metrics: tuple[str, ...]) -> dict:
    """Температура, при которой верный сегмент наиболее правдоподобен. Проверка: по одному срезу вне подбора."""
    segs = np.array([i.split("_")[0] for i in ref])
    s = [scores(q, list(ref.values()), metrics) for q in queries]
    grid = np.geomspace(0.01, 1, 60)
    ll = np.array([[np.log(probabilities(v, t)[segs == k].sum() + 1e-12) for v, k in zip(s, truth)] for t in grid])
    held, near = [], []
    for i in range(len(s)):
        t = grid[np.delete(ll, i, 1).sum(1).argmax()]
        p = probabilities(s[i], t)
        n = np.array([SEGMENTS.index(k) for k in segs])
        held.append(float(p[segs == truth[i]].sum()))
        near.append(float(p[np.abs(n - SEGMENTS.index(truth[i])) <= 1].sum()))
    return {"temperature": float(grid[ll.sum(1).argmax()]), "held_out_true_segment": held, "held_out_within_1": near}


def load_calibration(measure: str = "iou_shape") -> dict:
    """Калибровка, посчитанная заранее (spinalatlas.build.calibration): iou_shape — на семи срезах Рекседа, iou_stretch — на другой кошке."""
    return json.loads(resolve("pkg:calibration/level.json").read_text(encoding="utf-8"))[measure]


def by_segment(p: np.ndarray, ids: list[str]) -> dict[str, float]:
    out: dict[str, float] = {}
    for i, v in zip(ids, p):
        out[i.split("_")[0]] = out.get(i.split("_")[0], 0.0) + float(v)
    return out


def zone(prob: dict[str, float], least: float = 0.7) -> dict | None:
    """Отдел, на который приходится почти вся вероятность: сегменты внутри него бывают неразличимы, а сам он узнаётся. У другого атласа отделы не заданы."""
    names, found = list(prob), []
    for a, b in load_calibration("zones"):
        if a in prob and b in prob:
            found.append((sum(prob[s] for s in names[names.index(a):names.index(b) + 1]), a, b))
    if not found or max(found)[0] < least:
        return None
    mass, a, b = max(found)
    return {"name": f"{a}–{b}", "mass": float(mass)}


def fraction_likelihood(query: np.ndarray, ref: np.ndarray, log_sd: float) -> np.ndarray:
    """Мягкое ограничение по доле серого вещества: строки — срезы, столбцы — позиции атласа."""
    return np.exp(-0.5 * (np.log(np.asarray(query, float)[:, None] / ref[None]) / log_sd) ** 2)


def _gray_to_white(fraction) -> np.ndarray:
    """Логарифм отношения серого вещества к белому. Доля приходит из масок, поэтому крайности отсекаются."""
    f = np.clip(np.asarray(fraction, float), 0.01, 0.99)
    return np.log(f / (1 - f))


def age_likelihood(query, ref: np.ndarray, log_shift: float, log_sd: float) -> np.ndarray:
    """То же для животного, возраст которого известен: сравнивается отношение серого вещества к белому, у детёныша белого меньше.

    Поправлять саму долю нельзя: «вдвое больше, чем в атласе» на крестцовых сегментах дало бы больше, чем бывает.
    """
    return np.exp(-0.5 * ((_gray_to_white(query)[:, None] - _gray_to_white(ref)[None] - log_shift) / log_sd) ** 2)


def load_ages(*, v2: bool = False) -> dict[str, dict]:
    """Для каждого возраста: насколько логарифм отношения серого к белому больше, чем в атласе взрослой кошки, и каков разброс у животных."""
    if v2:
        data = json.loads(resolve("pkg:calibration/level.json").read_text(encoding="utf-8"))
        if "age_v2" in data:
            return data["age_v2"]
    return load_calibration("age")


def age_params(age_group: str = "", age_days: int | None = None, *, v2: bool = False) -> dict | None:
    """Параметры сдвига log(GM/WM) и разброса для заданной возрастной группы или точного возраста в днях.

    При v2=True и указанном age_days используется гладкая постнатальная кривая миелинизации:
    log_shift(d) = shift_p0 * exp(-d / tau_days) (зануляется при d >= adult_days).
    """
    if v2 and age_days is not None:
        d = max(0, int(age_days))
        curve = load_calibration("age_curve")
        if d >= int(curve["adult_days"]):
            return {"log_shift": 0.0, "log_sd": float(curve["sd_adult"]), "age_days": d}
        decay = float(np.exp(-d / float(curve["tau_days"])))
        shift = float(curve["shift_p0"]) * decay
        sd = float(curve["sd_adult"]) + (float(curve["sd_p0"]) - float(curve["sd_adult"])) * decay
        return {"log_shift": round(shift, 4), "log_sd": round(sd, 4), "age_days": d}
    if age_group:
        return dict(load_ages(v2=v2)[age_group])
    return None


GROWN = 3.0  # во столько раз «взрослое» должно быть правдоподобнее, чтобы спорить с указанным «котёнком»


def seems(shape: np.ndarray, fraction: float, ref: np.ndarray, given: str = "", *, age_days: int | None = None, v2: bool = False) -> str:
    """Какому возрасту больше подходит срез: при каком из них форма и доля серого вещества согласуются лучше.

    Поясничный срез котёнка похож на крестцовый взрослой кошки, поэтому с указанным «котёнком» программа спорит только с запасом.
    При известном точном возрасте (age_days) в v2 сравнение ведётся против плавной кривой этого дня, без ложных срабатываний на P28–P90.
    """
    ages = load_ages(v2=v2)
    if v2 and age_days is not None:
        given_params = age_params(given, age_days, v2=True)
        group = "adult" if int(age_days) >= int(load_calibration("age_curve")["adult_days"]) else "young"
        other = "young" if group == "adult" else "adult"
        fit_given = float(shape @ age_likelihood([fraction], ref, given_params["log_shift"], given_params["log_sd"])[0])
        fit_other = float(shape @ age_likelihood([fraction], ref, **ages[other])[0])
        return other if fit_other >= GROWN * fit_given else group
    fits = {a: float(shape @ age_likelihood([fraction], ref, **ages[a])[0]) for a in ages}
    if given == "young" and fits["adult"] < GROWN * fits["young"]:
        return given
    return max(fits, key=fits.get)


def monotone_path(p: np.ndarray) -> np.ndarray:
    """Самая вероятная последовательность позиций для срезов, идущих от ростральных к каудальным.

    Единственное условие — позиция не возвращается назад; пропуски и повторы не штрафуются.
    """
    if p.ndim != 2 or not p.size or not np.isfinite(p).all() or (p < 0).any():
        raise ValueError("для серии нужны конечные неотрицательные веса позиций")
    # Ноль — жёсткий запрет, тогда как сколь угодно малый положительный вес допустим.
    s = np.full(p.shape, -np.inf)
    np.log(p, out=s, where=p > 0)
    n, m = s.shape
    back = np.zeros((n, m), int)
    cur = s[0].copy()
    if not np.isfinite(cur).any():
        raise ValueError("конфликт порядка серии: у среза 1 нет допустимой позиции")
    for i in range(1, n):
        lead = np.maximum.accumulate(cur)
        arg = np.where(cur == lead, np.arange(m), 0)
        back[i] = np.maximum.accumulate(arg)
        cur = lead + s[i]
        if not np.isfinite(cur).any():
            raise ValueError(f"конфликт порядка серии: для среза {i + 1} нет допустимой позиции после предыдущих срезов")
    out = [int(cur.argmax())]
    for i in range(n - 1, 0, -1):
        out.append(int(back[i, out[-1]]))
    return np.array(out[::-1])
