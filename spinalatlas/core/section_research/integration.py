"""Advisory path for adult myelin sections. Never selects a registration target."""
from __future__ import annotations

import logging
from functools import partial
from zipfile import BadZipFile

import cv2
import numpy as np

from .. import evidence, map_quality, segments, series_research
from . import diagnostics, horn, orientation, profile, stability, ventral

LOG = logging.getLogger(__name__)
INVALID = (ValueError, ArithmeticError, np.linalg.LinAlgError, cv2.error, OSError, LookupError, EOFError, BadZipFile)
VERSION = 3


def _skip(version: int, code: str, message: str, *, refused: bool = True) -> dict:
    return {"version": version, "status": "refused" if refused else "unavailable", "reasons": [code], "message": message}


def _sensitivity(masks: np.ndarray, base: np.ndarray, result: int, predict) -> tuple[list[str], list[str]]:
    """Local one-pixel changes at fixed weights, a warning only."""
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


def hypothesis(data: dict, cfg: dict, level: dict) -> dict:
    """A previous rejection takes precedence over any extra numerical prediction."""
    version = cfg.get("research_version", VERSION)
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
    shifted, probes = _sensitivity(masks, base, proposed, predict)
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
        # Keep the actual evidence for auditing a peak change without
        # replacing the calibrated inputs used by the series estimator.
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


def _series(data: dict, section: dict, um_per_px: float) -> dict:
    # Original pixel count before rotation, not area of the standardized mask.
    pixel_mm = um_per_px / (1000.0 * section["scale"])
    gray = section["gm"] > 0
    cord = section["cord"] > 0
    if np.any(gray & ~cord):
        raise ValueError("Серое вещество выходит за границу среза")
    return series_research.prepare(data["masks"], data["base"], data["learned"],
                                   float(gray.sum() * pixel_mm**2), float((cord & ~gray).sum() * pixel_mm**2),
                                   um_per_px=um_per_px)


def attach(res: dict, cfg: dict, upright: dict, sides: dict, section: dict) -> None:
    """Append advisory fields after the primary map has passed all of its checks."""
    level = res["level"]
    version = cfg.get("research_version", VERSION)
    if (level["refused"] or not map_quality.checked(cfg) or version not in (1, 2, VERSION)
            or cfg.get("atlas_dir", segments.BUILTIN) != segments.BUILTIN
            or cfg["stain"] != "myelin" or cfg["level"].get("age") not in (None, "", "adult")):
        return
    try:
        data = evidence.predict(upright, sides)
        note = hypothesis(data, cfg, level)
    except INVALID:
        LOG.warning("Дополнительная оценка среза недоступна", exc_info=True)
        level["research"] = _skip(version, "invalid_input", "Проверьте полноту контуров и доступность данных модели.", refused=False)
        return
    level["research"] = note
    if (cfg.get("um_per_px") and note.get("segment") and "ambiguous_orientation" not in note["reasons"]):
        try:
            res["series_evidence"] = _series(data, section, cfg["um_per_px"])
        except INVALID:
            LOG.warning("Площади сечения для серии недоступны", exc_info=True)
            note["series_unavailable"] = True
