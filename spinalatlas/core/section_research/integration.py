"""Дополнительная оценка уровня среза (v4: регуляризованная иерархическая модель; v1–v3: точный повтор 0.0.2)."""
from __future__ import annotations

import logging
from functools import partial
from zipfile import BadZipFile

import cv2
import numpy as np

from .. import evidence, map_quality, morphology, segment, segments, series_research
from . import diagnostics, horn, orientation, profile, stability, v4, ventral

LOG = logging.getLogger(__name__)
INVALID = (ValueError, ArithmeticError, np.linalg.LinAlgError, cv2.error, OSError, LookupError, EOFError, BadZipFile)
VERSION = 4
_DEFAULT_PREDICT = evidence.predict


def _skip(version: int, code: str, message: str, *, refused: bool = True) -> dict:
    return {"version": version, "status": "refused" if refused else "unavailable", "reasons": [code], "message": message}


def _sensitivity_legacy(masks: np.ndarray, base: np.ndarray, result: int, predict) -> tuple[list[str], list[str]]:
    """Локальные 1-пиксельные пробы для точного повтора v1–v3."""
    shifted = []
    probes = []
    for name, pair in diagnostics.local_probes(masks):
        try:
            candidate = int(predict(pair, base)["segment"][0])
        except INVALID:
            shifted.append(name + "_invalid")
            continue
        if abs(candidate - result) > 1:
            shifted.append(name)
        if name.startswith("ventral_"):
            probes.append(segments.CAT[candidate])
    return shifted, probes if len(probes) == 2 else []


def _hypothesis_v4(data: dict, cfg: dict, level: dict) -> dict:
    """Чистая иерархическая вероятностная оценка v4 без каскада пороговых правил."""
    if not data["valid_geometry"][0]:
        return _skip(4, "geometry", "Проверьте контуры серого вещества и всего сечения.")
    masks, base, learned = data["masks"], data["base"], data["learned"]
    if orientation.alert(masks)[0]:
        return _skip(4, "orientation", "Возможно, срез перевёрнут. Проверьте, что дорсальная сторона сверху, и повторите расчёт.")

    res = v4.predict(masks, base, learned)
    proposed = int(res["segment"][0])
    reg_idx = int(res["region"][0])
    name = segments.CAT[proposed]
    alt_idx = int(res["alternative"][0])
    alt_name = segments.CAT[alt_idx]
    lo_idx, hi_idx = int(res["interval"][0, 0]), int(res["interval"][0, 1])
    mass1 = float(res["mass_within_1"][0])
    ent = float(res["entropy"][0])
    probs = res["probs"][0]
    reg_w = res["region_weights"][0]
    shifted = v4.sensitivity(masks, base, learned, proposed)

    reasons: list[str] = []
    notes: list[str] = []
    if not orientation.alert(masks[:, :, ::-1, ::-1])[0]:
        reasons.append("ambiguous_orientation")
        notes.append("Направление неоднозначно. Проверьте дорсальную сторону.")
    if not cfg["level"].get("age"):
        reasons.append("age_unknown")
        notes.append("Возраст не указан. Метод рассчитан на взрослую кошку.")
    if level.get("refused"):
        reasons.append("primary_refused")
        notes.append("Основная оценка отказалась от карты; приведена независимая вероятностная оценка для сверки и серии.")
    elif name != level.get("best_segment"):
        reasons.append("differs")
        primary = level.get("best_segment")
        if primary in segments.CAT and abs(segments.CAT.index(primary) - proposed) >= 4:
            reasons.append("large_disagreement")
            notes.append(f"Оценки {primary} и {name} расходятся минимум на четыре сегмента. Сверьте ориентацию, контуры и положение в серии.")
    if mass1 < 0.50 or ent > 0.55:
        reasons.append("low_confidence")
        notes.append(f"Широкий доверительный интервал ({segments.CAT[lo_idx]}–{segments.CAT[hi_idx]}, ±1 сегмент: {round(100 * mass1)} %). Проверьте по соседним срезам.")
    fixed = (cfg.get("position") or "").split("_", 1)[0]
    if fixed and fixed != name:
        reasons.append("manual_position")
        notes.append(f"Для карты сохранена заданная позиция {cfg['position']}.")
    if limit := cfg["level"].get("limit"):
        if name not in segments.allowed(segments.CAT, limit):
            reasons.append("outside_limit")
            notes.append("Дополнительная оценка выходит за заданный диапазон. Для карты сохраняется диапазон из протокола.")
    if alt_name != name:
        reasons.append("boundary")
        notes.append(f"Есть конкурирующая гипотеза — {alt_name}.")
    if shifted:
        reasons.append("sensitive")
        notes.append("Оценка чувствительна к небольшим изменениям обводки.")

    return {
        "version": 4,
        "status": "review" if reasons else "research_only",
        "segment": name,
        "region": morphology.REGIONS[reg_idx],
        "interval": [segments.CAT[lo_idx], segments.CAT[hi_idx]],
        "mass_within_1": round(mass1, 4),
        "entropy": round(ent, 4),
        "region_weights": {r: round(float(w), 4) for r, w in zip(morphology.REGIONS, reg_w)},
        "profile": {s: round(float(p), 6) for s, p in zip(segments.CAT, probs)},
        "local_changes": shifted,
        "reasons": reasons,
        "message": " ".join(notes),
        **({"alternative": alt_name} if alt_name != name else {}),
    }


def _hypothesis_legacy(data: dict, cfg: dict, level: dict, version: int) -> dict:
    """Точный повтор исследовательской оценки v1–v3 (сборка 0.0.2)."""
    if not data["valid_geometry"][0]:
        return _skip(version, "geometry", "Проверьте контуры серого вещества и всего сечения.")
    masks, base = data["masks"], data["base"]
    if orientation.alert(masks)[0]:
        return _skip(version, "orientation", "Возможно, срез перевёрнут. Проверьте, что дорсальная сторона сверху, и повторите расчёт.")
    if not data["accepted"][0]:
        return _skip(version, "low_mass", "На самый вероятный сегмент и два соседних приходится меньше половины веса дополнительной модели.")
    if version == 3:
        result = profile.predict(masks, base, data["learned"])
        weights = result["adjusted"]
        predict = partial(profile.predict, learned=data["learned"], fixed=weights)
    else:
        predict = stability.predict if version == 1 else ventral.predict
        result = predict(masks, base)
        weights = base
    proposed = int(result["segment"][0])
    contour_level = int(result.get("previous_segment", result["segment"])[0])
    previous = int(result.get("before", result["segment"])[0])
    before = segments.CAT[previous]
    name = segments.CAT[proposed]
    alternate = segments.CAT[int(result["alternative"][0])]
    raw_peak = int(base[0].argmax())
    peak = int(weights[0].argmax())
    compare = diagnostics.fuse(weights, data["learned"], calls=result["stable"])
    shifted, probes = _sensitivity_legacy(masks, base, proposed, predict)
    reasons: list[str] = []
    notes: list[str] = []
    if not orientation.alert(masks[:, :, ::-1, ::-1])[0]:
        reasons.append("ambiguous_orientation")
        notes.append("Направление неоднозначно. Проверьте дорсальную сторону.")
    if not cfg["level"].get("age"):
        reasons.append("age_unknown")
        notes.append("Возраст не указан. Метод рассчитан на взрослую кошку.")
    if name != level["best_segment"]:
        reasons.append("differs")
        primary = level["best_segment"]
        if primary in segments.CAT and abs(segments.CAT.index(primary) - proposed) >= 4:
            reasons.append("large_disagreement")
            notes.append(f"Оценки {primary} и {name} расходятся минимум на четыре сегмента. Сверьте ориентацию, контуры и положение в серии.")
    fixed = (cfg.get("position") or "").split("_", 1)[0]
    if fixed and fixed != name:
        reasons.append("manual_position")
        notes.append(f"Для карты сохранена заданная позиция {cfg['position']}.")
    if limit := cfg["level"].get("limit"):
        if name not in segments.allowed(segments.CAT, limit):
            reasons.append("outside_limit")
            notes.append("Дополнительная оценка выходит за заданный диапазон. Для карты сохраняется диапазон из протокола.")
    if result["review"][0]:
        reasons.append(str(result["action"][0]))
        notes.append("Форма среза и веса отделов требуют сверки.")
    if rule := str(result["thoracic"][0]):
        reasons.append("thoracic_" + rule)
        earlier = segments.CAT[int(result["safe"][0])]
        notes.append(f"Проверка формы всего среза и серого вещества изменила грудную оценку с {earlier} на {before}.")
        if abs(int(result["safe"][0]) - previous) >= 4:
            reasons.append("large_correction")
            notes.append("Поправка составляет не менее четырёх сегментов. Проверьте обе гипотезы по соседним срезам.")
    if result["thoracic_veto"][0]:
        reasons.append("thoracic_veto")
        notes.append("Наружный контур указывает на T10, но форма серого вещества вызывает сомнения. Проверьте обводку.")
    extra = {}
    if version == 3:
        extra["profile_weights"] = {
            "input": dict(zip(segments.CAT, map(float, base[0]))),
            "adjusted": dict(zip(segments.CAT, map(float, weights[0]))),
        }
    if version >= 2 and (previous != proposed or before.startswith("T") or name.startswith("T")):
        changed = previous != proposed
        unstable = any(item.startswith("ventral_") for item in shifted)
        extra["ventral"] = {"before": before, "probes": probes, "changed": changed, "review": changed or unstable}
        if previous != contour_level:
            reasons.append("ventral_" + str(result["ventral_rule"][0]))
            interim = segments.CAT[contour_level]
            notes.append(f"Дополнительная проверка формы среза изменила гипотезу с {before} на {interim}. Проверьте контуры и соседние срезы.")
            if horn.DEPT[previous] != horn.DEPT[contour_level]:
                reasons.append("department_change")
                notes.append("Гипотезы относятся к разным отделам. Сверьте отдел по независимым данным.")
            if abs(previous - contour_level) >= 4 and "large_correction" not in reasons:
                reasons.append("large_correction")
                notes.append("Расхождение составляет не менее четырёх сегментов.")
    if version == 3 and (raw_peak != peak or contour_level != proposed):
        switched = horn.DEPT[raw_peak] != horn.DEPT[peak] or horn.DEPT[contour_level] != horn.DEPT[proposed]
        review = bool(switched or abs(raw_peak - peak) > 1 or contour_level != proposed)
        extra["profile_check"] = {
            "before": segments.CAT[raw_peak], "shape": segments.CAT[int(result["shape"][0])],
            "after": segments.CAT[peak], "review": review,
        }
        if review:
            reasons.append("profile_review")
        if contour_level != proposed:
            reasons.append("profile_revision")
            notes.append(f"После проверки профиля дополнительная оценка изменилась с {segments.CAT[contour_level]} на {name}.")
        if switched and "department_change" not in reasons:
            reasons.append("department_change")
            notes.append("При проверке профиля изменился предполагаемый отдел. Сверьте его по протоколу и соседним срезам.")
        if max(abs(raw_peak - peak), abs(contour_level - proposed)) >= 4 and "large_correction" not in reasons:
            reasons.append("large_correction")
            notes.append("Расхождение составляет не менее четырёх сегментов.")
    if alternate != name:
        reasons.append("boundary")
    if compare["flag"][0]:
        reasons.append("competing_departments")
        notes.append("Сопоставьте шейный и поясничный отделы.")
    if shifted:
        reasons.append("sensitive")
        notes.append("Оценка чувствительна к небольшим изменениям обводки.")
    return {
        "version": version,
        **extra,
        "status": "review" if reasons else "research_only",
        "segment": name, "region": horn.REGIONS[horn.DEPT[proposed]], "baseline": segments.CAT[peak],
        "mass_within_1_baseline": float(data["mass_1"][0]),
        "donor": segments.CAT[int(result["horn"][0])],
        "contour": segments.CAT[int(result["stable"][0])],
        "regional": segments.CAT[int(result["safe"][0])],
        "profile": segments.CAT[int(compare["call"][0])],
        "region_weights": dict(zip(horn.REGIONS, map(float, result["mass"][0]))),
        "local_changes": shifted, "reasons": reasons, "message": " ".join(notes),
        **({"alternative": alternate} if alternate != name else {}),
    }


def hypothesis(data: dict, cfg: dict, level: dict) -> dict:
    """Точка входа для расчёта исследовательской оценки (v4 по умолчанию, v1–v3 для точного повтора)."""
    version = cfg.get("research_version", VERSION)
    if version == 4:
        return _hypothesis_v4(data, cfg, level)
    return _hypothesis_legacy(data, cfg, level, version)


def _areas_mm2(section: dict, um_per_px: float) -> tuple[float, float]:
    pixel_mm = um_per_px / (1000.0 * section["scale"])
    gray = section["gm"] > 0
    cord = section["cord"] > 0
    if np.any(gray & ~cord):
        raise ValueError("Серое вещество выходит за границу среза")
    return float(gray.sum() * pixel_mm**2), float((cord & ~gray).sum() * pixel_mm**2)


def _series_legacy(data: dict, section: dict, um_per_px: float) -> dict:
    gray_mm2, white_mm2 = _areas_mm2(section, um_per_px)
    return series_research.prepare(data["masks"], data["base"], data["learned"], gray_mm2, white_mm2, um_per_px=um_per_px)


def _series_v2(profile_dict: dict[str, float], gray_mm2: float, white_mm2: float | None, um_per_px: float,
               *, stain: str = "myelin", age_group: str = "", age_days: int | None = None) -> dict:
    vec = [float(profile_dict.get(s, 0.0)) for s in segments.CAT]
    total = sum(vec)
    if total <= 0:
        raise ValueError("Пустой профиль сегментов для серии")
    vec = [v / total for v in vec]
    return {
        "version": 2,
        "profile": vec,
        "gray_mm2": float(gray_mm2),
        "white_mm2": float(white_mm2) if white_mm2 is not None and white_mm2 > 0 else None,
        "um_per_px": float(um_per_px),
        "stain": stain,
        "age_group": age_group,
        **({"age_days": int(age_days)} if age_days is not None else {}),
    }


def attach(res: dict, cfg: dict, upright: dict, sides: dict, section: dict) -> None:
    """Добавляет исследовательскую оценку и данные для серии.

    Для v1–v3 сохраняется прежнее поведение (только при принятой основной карте взрослой кошки).
    Для v4 оценка и series_evidence отвязаны от level['refused'], чтобы грудные срезы, NeuN и котята
    участвовали в совместном декодировании серии.
    """
    level = res["level"]
    version = cfg.get("research_version", VERSION)
    if not map_quality.checked(cfg) or version not in (1, 2, 3, VERSION) or cfg.get("atlas_dir", segments.BUILTIN) != segments.BUILTIN:
        return

    # Точный повтор legacy v1–v3
    if version <= 3:
        if level["refused"] or cfg["stain"] != "myelin" or cfg["level"].get("age") not in (None, "", "adult"):
            return
        try:
            data = evidence.predict(upright, sides)
            note = _hypothesis_legacy(data, cfg, level, version)
        except INVALID:
            LOG.warning("Дополнительная оценка среза недоступна", exc_info=True)
            level["research"] = _skip(version, "invalid_input", "Проверьте полноту контуров и доступность данных модели.", refused=False)
            return
        level["research"] = note
        if cfg.get("um_per_px") and note.get("segment") and "ambiguous_orientation" not in note["reasons"]:
            try:
                res["series_evidence"] = _series_legacy(data, section, cfg["um_per_px"])
            except INVALID:
                LOG.warning("Площади сечения для серии недоступны", exc_info=True)
                note["series_unavailable"] = True
        return

    # Версия 4: работает при валидном контуре даже если основная карта отказалась (например, в грудном отделе).
    if cfg["stain"] != "myelin" or segment.NOT_BUTTERFLY in (res.get("doubts") or []):
        return
    age = cfg["level"].get("age") or ""
    age_days = cfg["level"].get("age_days")
    if age == "young" or (age_days is not None and int(age_days) < 180):
        # Для котят взрослая v4-оценка не применяется, но площади и базовый профиль сохраняются для декодера серии.
        if cfg.get("um_per_px") and level.get("segments"):
            try:
                g_mm2, w_mm2 = _areas_mm2(section, cfg["um_per_px"])
                res["series_evidence"] = _series_v2(level["segments"], g_mm2, w_mm2, cfg["um_per_px"], stain="myelin", age_group="young", age_days=age_days)
            except INVALID:
                LOG.warning("Площади сечения для серии котёнка недоступны", exc_info=True)
        return
    if age not in ("", "adult"):
        return

    try:
        # В продуктовой v4 используем полный открытый банк доноров (включая SPARC CatSpine5),
        # сохраняя совместимость с monkeypatch evidence.predict(upright, sides) в тестах.
        if evidence.predict is _DEFAULT_PREDICT:
            data = evidence.predict(upright, sides, holdout="all")
        else:
            data = evidence.predict(upright, sides)
        note = _hypothesis_v4(data, cfg, level)
    except INVALID:
        LOG.warning("Дополнительная оценка среза v4 недоступна", exc_info=True)
        level["research"] = _skip(4, "invalid_input", "Проверьте полноту контуров и доступность данных модели.", refused=False)
        return
    level["research"] = note
    if cfg.get("um_per_px") and note.get("segment") and "ambiguous_orientation" not in note["reasons"]:
        try:
            g_mm2, w_mm2 = _areas_mm2(section, cfg["um_per_px"])
            res["series_evidence"] = _series_v2(note["profile"], g_mm2, w_mm2, cfg["um_per_px"], stain="myelin", age_group=age)
        except INVALID:
            LOG.warning("Площади сечения для серии недоступны", exc_info=True)
            note["series_unavailable"] = True


def attach_neun(res: dict, cfg: dict, halves_shapes: np.ndarray, gm_mask: np.ndarray) -> None:
    """Добавляет GM-only вероятностную оценку v4 для среза NeuN взрослой кошки (без внешнего контура).

    Работает и при отказе основной оценки, чтобы NeuN-срезы получали калиброванный 90 % интервал
    и участвовали в байесовском декодировании серии. Для котят (young / < 180 дней) и старых повторов
    (research_version=None) не применяется.
    """
    level = res.get("level")
    version = cfg.get("research_version", VERSION)
    if (
        not isinstance(level, dict)
        or version != VERSION
        or not map_quality.checked(cfg)
        or cfg.get("atlas_dir", segments.BUILTIN) != segments.BUILTIN
    ):
        return

    spec = cfg.get("specimen") or {}
    lev_cfg = cfg.get("level") or {}
    age = spec.get("age_group") or lev_cfg.get("age") or ""
    age_days = spec.get("age_days") if spec.get("age_days") is not None else lev_cfg.get("age_days")
    if age == "young" or (age_days is not None and int(age_days) < 180) or age not in ("", "adult"):
        return

    try:
        out = v4.predict_gm(halves_shapes, gm_mask)
    except INVALID:
        LOG.warning("GM-only оценка v4 для NeuN недоступна", exc_info=True)
        return

    proposed = int(out["segment"][0])
    reg_idx = int(out["region"][0])
    name = segments.CAT[proposed]
    alt_idx = int(out["alternative"][0])
    alt_name = segments.CAT[alt_idx]
    lo_idx, hi_idx = int(out["interval"][0, 0]), int(out["interval"][0, 1])
    mass1 = float(out["mass_within_1"][0])
    ent = float(out["entropy"][0])
    probs = out["probs"][0]
    reg_w = out["region_weights"][0]

    reasons: list[str] = ["gm_only"]
    notes: list[str] = ["Оценка построена только по форме серого вещества (без внешнего контура среза)."]
    if not age and age_days is None:
        reasons.append("age_unknown")
        notes.append("Возраст не указан. Метод рассчитан на взрослую кошку.")
    if level.get("refused"):
        reasons.append("primary_refused")
        notes.append("Основная оценка отказалась от карты; приведена вероятностная оценка для сверки и серии.")
    elif name != level.get("best_segment"):
        reasons.append("differs")
        primary = level.get("best_segment")
        if primary in segments.CAT and abs(segments.CAT.index(primary) - proposed) >= 4:
            reasons.append("large_disagreement")
            notes.append(f"Оценки {primary} и {name} расходятся минимум на четыре сегмента. Сверьте контур и положение в серии.")
    if mass1 < 0.50 or ent > 0.55:
        reasons.append("low_confidence")
        notes.append(f"Широкий доверительный интервал ({segments.CAT[lo_idx]}–{segments.CAT[hi_idx]}, ±1 сегмент: {round(100 * mass1)} %). Проверьте по соседним срезам.")
    fixed = (cfg.get("position") or "").split("_", 1)[0]
    if fixed and fixed != name:
        reasons.append("manual_position")
        notes.append(f"Для карты сохранена заданная позиция {cfg['position']}.")
    if limit := (cfg.get("level") or {}).get("limit"):
        if name not in segments.allowed(segments.CAT, limit):
            reasons.append("outside_limit")
            notes.append("Дополнительная оценка выходит за заданный диапазон. Для карты сохраняется диапазон из протокола.")
    if alt_name != name:
        reasons.append("boundary")
        notes.append(f"Есть конкурирующая гипотеза — {alt_name}.")

    level["research"] = {
        "version": 4,
        "mode": "gm_only",
        "status": "review" if len(reasons) > 1 else "research_only",
        "segment": name,
        "region": morphology.REGIONS[reg_idx],
        "interval": [segments.CAT[lo_idx], segments.CAT[hi_idx]],
        "mass_within_1": round(mass1, 4),
        "entropy": round(ent, 4),
        "region_weights": {r: round(float(w), 4) for r, w in zip(morphology.REGIONS, reg_w)},
        "profile": {s: round(float(p), 6) for s, p in zip(segments.CAT, probs)},
        "local_changes": [],
        "reasons": reasons,
        "message": " ".join(notes),
        **({"alternative": alt_name} if alt_name != name else {}),
    }
