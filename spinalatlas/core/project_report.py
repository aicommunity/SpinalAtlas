"""Итоговые отчёты проекта: многолистовой Excel (.xlsx) и автономный печатный HTML с векторными картами."""
from __future__ import annotations

import json
from datetime import datetime, timezone
from html import escape
from pathlib import Path
from typing import Any

from . import figure, report, summary, xlsx
from .regions import A1, ORDER

_A1_GROUPS = list(dict.fromkeys(A1.values()))
_A1_COLORS = {
    "дорсальный рог": "#2f7f6f",
    "промежуточная зона": "#d9a441",
    "вентральный рог": "#c0392b",
    "центральная область": "#7d6bb3",
}
_STAIN_RU = {"myelin": "миелин", "neun": "NeuN", "other": "другая", "": "не указана"}
_AGE_RU = {"adult": "взрослое", "young": "котёнок / детёныш", "": "не указан"}
_SEX_RU = {"female": "самка", "male": "самец", "": "неизвестно"}


def _r(val: Any, ndigits: int = 4) -> Any:
    if isinstance(val, float):
        return round(val, ndigits)
    return val


def _fmt(val: Any, ndigits: int = 2) -> str:
    if val is None or val == "":
        return "—"
    if isinstance(val, int):
        return f"{val:,}".replace(",", " ")
    if isinstance(val, float):
        return f"{val:.{ndigits}f}".replace(".", ",")
    return str(val)


def _a1_rows(accepted_rows: list[dict]) -> list[dict]:
    """Сворачивает пластины A2–A3 в крупные анатомические области A1 по каждому принятому срезу."""
    out: list[dict] = []
    for s in accepted_rows:
        by_group: dict[str, dict[str, Any]] = {}
        for r in s.get("regions") or []:
            grp = r.get("group") or A1.get(r.get("region", ""), "")
            if not grp:
                continue
            acc = by_group.setdefault(grp, {"neurons": 0, "has_neurons": False, "area_mm2": 0.0, "has_area": False, "share": 0.0, "has_share": False})
            if r.get("neurons") is not None:
                acc["neurons"] += int(r["neurons"])
                acc["has_neurons"] = True
            if r.get("area_mm2") is not None:
                acc["area_mm2"] += float(r["area_mm2"])
                acc["has_area"] = True
            if r.get("share") is not None:
                acc["share"] += float(r["share"])
                acc["has_share"] = True
        for grp in _A1_GROUPS:
            if grp not in by_group:
                continue
            acc = by_group[grp]
            neurons_v = acc["neurons"] if acc["has_neurons"] else None
            area_v = acc["area_mm2"] if acc["has_area"] else None
            share_v = acc["share"] if acc["has_share"] else None
            density_v = (neurons_v / area_v) if (neurons_v is not None and area_v is not None and area_v > 0) else None
            out.append({
                "section": s["section"],
                "name": s["name"],
                "order": s.get("order"),
                "level": s["level"],
                "stain": s["stain"],
                "group": grp,
                "neurons": neurons_v,
                "area_mm2": area_v,
                "density": density_v,
                "share": share_v,
            })
    return out


def _flat_questions(questions_doc: dict | None, section_names: dict[str, str]) -> list[dict]:
    """Разворачивает вопросы эксперта (общие + по срезам) в плоский список строк для таблиц."""
    if not isinstance(questions_doc, dict):
        return []
    rows: list[dict] = []
    for q in questions_doc.get("general") or []:
        ans = str(q.get("answer") or "")
        note = str(q.get("note") or "")
        rows.append({
            "scope": "Общий вопрос по проекту",
            "prompt": str(q.get("prompt") or ""),
            "status": "отвечен" if (ans or note) else "ожидает",
            "answer": ans,
            "confidence": str(q.get("confidence") or ""),
            "note": note,
            "author": str(q.get("answered_by") or ""),
        })
    for sec in questions_doc.get("sections") or []:
        uid = str(sec.get("section_uid") or "")
        label = str(section_names.get(uid) or uid)
        st = str(sec.get("status") or "pending")
        for q in sec.get("questions") or []:
            ans = str(q.get("answer") or "")
            note = str(q.get("note") or "")
            rows.append({
                "scope": label,
                "prompt": str(q.get("prompt") or ""),
                "status": "отвечен" if (ans or note) else st,
                "answer": ans,
                "confidence": str(q.get("confidence") or ""),
                "note": note,
                "author": str(q.get("answered_by") or ""),
            })
    return rows


def section_thumbnail_svg(run_dir: Path, level: str = "") -> str:
    """Строит лёгкую векторную миниатюру карты среза (SVG) из contours.geojson и result.json."""
    geo_path = run_dir / "contours.geojson"
    res_path = run_dir / "result.json"
    if not geo_path.is_file() or not res_path.is_file():
        return ""
    try:
        geo = json.loads(geo_path.read_text(encoding="utf-8"))
        res = json.loads(res_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return ""

    cands = res.get("candidates")
    if isinstance(cands, dict):
        top_cand = next(iter(cands), None)
    elif isinstance(cands, list) and cands:
        top_cand = cands[0].get("id") if isinstance(cands[0], dict) else cands[0]
    else:
        top_cand = None

    cord_rings: list[list[list[float]]] = []
    gray_rings: list[list[list[float]]] = []
    region_polys: list[tuple[str, list[list[list[float]]]]] = []

    def _collect_rings(geom: dict) -> list[list[list[float]]]:
        gtype = geom.get("type")
        coords = geom.get("coordinates") or []
        if gtype == "Polygon":
            return [ring for ring in coords if len(ring) >= 3]
        if gtype == "MultiPolygon":
            out_r = []
            for poly in coords:
                for ring in poly:
                    if len(ring) >= 3:
                        out_r.append(ring)
            return out_r
        return []

    for feat in geo.get("features") or []:
        props = feat.get("properties") or {}
        geom = feat.get("geometry") or {}
        rings = _collect_rings(geom)
        if not rings:
            continue
        pname = props.get("name")
        kind = props.get("kind")
        if ("candidate" not in props and pname == "cord") or kind == "cord":
            cord_rings.extend(rings)
        elif ("candidate" not in props and pname == "gray_matter") or kind == "gray":
            gray_rings.extend(rings)
        elif "candidate" in props or kind == "region":
            cand = props.get("candidate")
            if top_cand is None or cand in (None, top_cand):
                rname = pname or props.get("region") or "?"
                region_polys.append((rname, rings))

    anchor = gray_rings or cord_rings or [r for _, rs in region_polys for r in rs]
    if not anchor:
        return ""
    xs = [pt[0] for ring in anchor for pt in ring]
    ys = [pt[1] for ring in anchor for pt in ring]
    if not xs or not ys:
        return ""
    x0, x1 = min(xs), max(xs)
    y0, y1 = min(ys), max(ys)
    pw, ph = max(x1 - x0, 1.0), max(y1 - y0, 1.0)
    pad = 0.08 * max(pw, ph)
    vx0, vy0, vw, vh = x0 - pad, y0 - pad, pw + 2 * pad, ph + 2 * pad
    sw = max(vw, vh) * 0.008

    def _d(rings: list[list[list[float]]]) -> str:
        parts = []
        for ring in rings:
            step = max(1, len(ring) // 160)
            pts = ring[::step]
            if len(pts) >= 3:
                parts.append("M" + "L".join(f"{p[0]:.1f},{p[1]:.1f}" for p in pts) + "Z")
        return "".join(parts)

    layers: list[str] = []
    if cord_rings:
        layers.append(f'<path d="{_d(cord_rings)}" fill="#edf2f4" stroke="#9fb3bc" stroke-width="{sw:.2f}" fill-rule="evenodd"/>')
    if region_polys:
        reg_paths = []
        for name, rings in region_polys:
            col = report.COLORS.get(name, "#888888")
            reg_paths.append(f'<path d="{_d(rings)}" fill="{col}" fill-opacity="0.52" stroke="#1c2b30" stroke-width="{sw * 0.55:.2f}" fill-rule="evenodd"/>')
        layers.append("".join(reg_paths))
    if gray_rings:
        layers.append(f'<path d="{_d(gray_rings)}" fill="none" stroke="#00864b" stroke-width="{sw * 1.15:.2f}"/>')

    aria = escape(f"Карта среза {level}".strip())
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="{vx0:.1f} {vy0:.1f} {vw:.1f} {vh:.1f}" '
        f'width="180" height="130" role="img" aria-label="{aria}">{"".join(layers)}</svg>'
    )


def build_xlsx(
    project: dict,
    accepted_rows: list[dict],
    *,
    series_rows: list[dict] | None = None,
    distance_mm: dict[str, float] | None = None,
    pools_rows: list[dict] | None = None,
    questions_doc: dict | None = None,
    section_names: dict[str, str] | None = None,
    excluded: list[dict] | None = None,
    version: str = "",
) -> bytes:
    """Строит многолистовую книгу Excel (.xlsx) со сводкой проекта, A2–A3, A1, серией, пулами и вопросами."""
    sheets: list[xlsx.Sheet] = []

    # Лист 1: Сводка по принятым срезам + паспорт проекта в метаданных строк
    summary_headers = [
        "№ в серии", "Срез", "Сегмент", "Окраска", "Серое вещество, мм²",
        "Нейронов в сером", "Назначено областям", "Без области", "Вне серого",
        "Правка границ, %", "Автор заключения", "Примечание",
        "Проект", "Животное", "Вид", "Группа", "Возраст (группа)", "Возраст (дней)",
        "Расчёт", "Сборка",
    ]
    summary_rows = [
        [
            s.get("order"),
            s["name"],
            s["level"],
            _STAIN_RU.get(s.get("stain", ""), s.get("stain", "")),
            _r(s.get("gray_mm2"), 4),
            s.get("neurons"),
            s.get("assigned"),
            s.get("unassigned"),
            s.get("outside"),
            _r(s["manual_share"] * 100.0, 1) if s.get("manual_share") is not None else None,
            s.get("author", ""),
            s.get("note", ""),
            project.get("name", ""),
            project.get("animal", ""),
            project.get("species", ""),
            project.get("group", ""),
            project.get("age_group", ""),
            project.get("age_days"),
            s.get("job", ""),
            s.get("build") or version,
        ]
        for s in accepted_rows
    ]
    sheets.append(xlsx.Sheet("Сводка", summary_headers, summary_rows))

    # Лист 2: Пластины (A2–A3) — полностью совместимые с summary.csv числовые столбцы
    lamina_headers = list(summary.COLUMNS)
    lamina_rows = []
    for s in accepted_rows:
        for r in s.get("regions") or []:
            row_map = {
                "project": s["project"],
                "animal": s["animal"],
                "animal_group": s["animal_group"],
                "section": s["name"],
                "order": s.get("order"),
                "level": s["level"],
                "stain": s["stain"],
                "region": r["region"],
                "region_group": r["group"],
                "neurons": r.get("neurons"),
                "area_mm2": _r(r.get("area_mm2"), 6),
                "density_per_mm2": _r(r.get("density"), 4),
                "area_share": _r(r.get("share"), 6),
                "borders_by_human": int(bool(r.get("manual"))),
                "job": s["job"],
                "build": s.get("build") or version,
                "measurement_position": r.get("measurement_position"),
                "density_status": r.get("density_status"),
                "sure": _r(r.get("sure"), 4),
                "section_assigned": s.get("assigned"),
                "section_unassigned": s.get("unassigned"),
                "section_outside": s.get("outside"),
                **{k: _r(s.get(k), 6) for k in summary.TRACE},
            }
            lamina_rows.append([row_map.get(col) for col in lamina_headers])
    sheets.append(xlsx.Sheet("Пластины (A2-A3)", lamina_headers, lamina_rows))

    # Лист 3: Крупные области (A1)
    a1 = _a1_rows(accepted_rows)
    a1_headers = ["№ в серии", "Срез", "Сегмент", "Окраска", "Крупная область (A1)", "Нейронов", "Площадь, мм²", "Плотность, на мм²", "Доля серого вещества"]
    a1_data = [
        [r["order"], r["name"], r["level"], _STAIN_RU.get(r["stain"], r["stain"]), r["group"], r["neurons"], _r(r["area_mm2"], 5), _r(r["density"], 3), _r(r["share"], 5)]
        for r in a1
    ]
    sheets.append(xlsx.Sheet("Крупные области (A1)", a1_headers, a1_data))

    # Лист 4: Серия (если есть)
    if series_rows:
        dist = distance_mm or {}
        ser_headers = ["№", "Срез", "Окраска", "Расстояние, мм", "Одиночный сегмент", "Совместный сегмент", "90% интервал", "Принято", "Сдвиг", "Отказ / примечание"]
        ser_data = []
        for idx, r in enumerate(series_rows, start=1):
            iv = r.get("interval")
            iv_s = f"{iv[0]}–{iv[1]}" if isinstance(iv, (list, tuple)) and len(iv) == 2 else ""
            note = r.get("excluded") or ("отказ одиночной оценки" if r.get("refused") else "")
            ser_data.append([
                idx,
                r.get("name", ""),
                _STAIN_RU.get(r.get("stain", ""), r.get("stain", "")),
                _r(dist.get(r.get("section", "")), 4),
                r.get("own") or "",
                r.get("joint") or "",
                iv_s,
                r.get("accepted") or "",
                "да" if r.get("moved") else "нет",
                note,
            ])
        sheets.append(xlsx.Sheet("Серия", ser_headers, ser_data))

    # Лист 5: Мышечные пулы (если есть)
    if pools_rows:
        pool_headers = [
            "Срез", "Сегмент", "Источник", "Мышца", "Группа", "Вероятность",
            "Ядро 50% (Л)", "Ядро 50% (П)", "Ядро 50% (Всего)",
            "Зона 90% (Л)", "Зона 90% (П)", "Зона 90% (Всего)",
        ]
        pool_data = [
            [
                p["section_name"], p["level"], p["source_title"], p["muscle_title"], p["group_title"],
                _r(p.get("chance"), 3),
                p["core_left"], p["core_right"], p["core_total"],
                p["wide_left"] if p.get("has_wide", True) else None,
                p["wide_right"] if p.get("has_wide", True) else None,
                p["wide_total"] if p.get("has_wide", True) else None,
            ]
            for p in pools_rows
        ]
        sheets.append(xlsx.Sheet("Мышечные пулы", pool_headers, pool_data))

    # Лист 6: Вопросы эксперта (если есть)
    q_rows = _flat_questions(questions_doc, section_names or {})
    if q_rows:
        q_headers = ["Срез / область", "Вопрос", "Статус", "Ответ", "Уверенность", "Примечание", "Автор"]
        q_data = [[q["scope"], q["prompt"], q["status"], q["answer"], q["confidence"], q["note"], q["author"]] for q in q_rows]
        sheets.append(xlsx.Sheet("Вопросы эксперта", q_headers, q_data))

    # Лист 7: Исключённые (если есть)
    if excluded:
        ex_headers = ["Срез", "Окраска", "Расчёт", "Причина исключения"]
        ex_data = [[e.get("name", ""), _STAIN_RU.get(e.get("stain", ""), e.get("stain", "")), e.get("job", ""), e.get("reason", "")] for e in excluded]
        sheets.append(xlsx.Sheet("Исключённые", ex_headers, ex_data))

    return xlsx.build_workbook(sheets)


def _a1_chart_svg(accepted_rows: list[dict], a1: list[dict]) -> str:
    """Строит компактный векторный график динамики крупных областей A1 вдоль принятых срезов."""
    if len(accepted_rows) < 2 or not a1:
        return ""
    has_density = any(r["density"] is not None for r in a1)
    has_neurons = any(r["neurons"] is not None for r in a1)
    has_area = any(r["area_mm2"] is not None for r in a1)
    metric = "density" if has_density else "neurons" if has_neurons else "area_mm2" if has_area else "share"
    titles = {
        "density": "Плотность нейронов по крупным областям A1, на мм²",
        "neurons": "Число нейронов по крупным областям A1",
        "area_mm2": "Площадь крупных областей A1, мм²",
        "share": "Доля серого вещества по крупным областям A1",
    }

    by_sec_grp = {(r["section"], r["group"]): r[metric] for r in a1 if r[metric] is not None}
    groups = [g for g in _A1_GROUPS if any((s["section"], g) in by_sec_grp for s in accepted_rows)]
    if not groups:
        return ""
    vals = [v for v in by_sec_grp.values() if v is not None]
    vmax = max(vals) if vals else 1.0
    if vmax <= 0:
        vmax = 1.0

    w, h = 760, 230
    left, right, top, bottom = 58, 18, 18, 42
    plot_w, plot_h = w - left - right, h - top - bottom
    n = len(accepted_rows)
    sx = lambda i: left + (plot_w * i) / max(1, n - 1)
    sy = lambda v: top + plot_h * (1.0 - v / (vmax * 1.08))

    parts = [f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {w} {h}" class="chart-svg" role="img" aria-label="{escape(titles[metric])}">']
    # Сетка Y
    for frac in (0.0, 0.25, 0.5, 0.75, 1.0):
        val = vmax * 1.08 * frac
        yy = sy(val)
        lbl = f"{val * 100:.0f}%" if metric == "share" else (f"{val:.2f}" if metric == "area_mm2" else f"{val:.0f}")
        parts.append(f'<line x1="{left}" y1="{yy:.1f}" x2="{w - right}" y2="{yy:.1f}" stroke="#e3eaec" stroke-width="1"/>')
        parts.append(f'<text x="{left - 8}" y="{yy:.1f}" text-anchor="end" dominant-baseline="central" font-size="11" fill="#55656c">{escape(lbl)}</text>')

    # Линии по группам A1
    for grp in groups:
        col = _A1_COLORS.get(grp, "#2b6cb0")
        d_cmds: list[str] = []
        dots: list[str] = []
        prev = False
        for i, s in enumerate(accepted_rows):
            v = by_sec_grp.get((s["section"], grp))
            if v is None:
                prev = False
                continue
            px, py = sx(i), sy(v)
            d_cmds.append(f"{'L' if prev else 'M'}{px:.1f},{py:.1f}")
            dots.append(f'<circle cx="{px:.1f}" cy="{py:.1f}" r="3.5" fill="{col}" stroke="#fff" stroke-width="1"/>')
            prev = True
        if d_cmds:
            parts.append(f'<path d="{"".join(d_cmds)}" fill="none" stroke="{col}" stroke-width="2.2"/>')
            parts.append("".join(dots))

    # Подписи X (до 12 равномерно распределённых меток, чтобы не наезжали)
    step = max(1, (n + 11) // 12)
    for i in range(0, n, step):
        s = accepted_rows[i]
        lbl = f"{s['level']}"
        parts.append(f'<text x="{sx(i):.1f}" y="{h - 14}" text-anchor="middle" font-size="11" fill="#33434a">{escape(lbl)}</text>')
    parts.append("</svg>")

    legend = "".join(
        f'<span class="leg-item"><i style="background:{_A1_COLORS.get(g, "#2b6cb0")}"></i>{escape(g)}</span>'
        for g in groups
    )
    return f'<h2>{escape(titles[metric])}</h2><div class="chart-box">{"".join(parts)}<div class="legend">{legend}</div></div>'


def build_html(
    project: dict,
    accepted_rows: list[dict],
    *,
    series_rows: list[dict] | None = None,
    distance_mm: dict[str, float] | None = None,
    thumbnails: dict[str, str] | None = None,
    pools_rows: list[dict] | None = None,
    questions_doc: dict | None = None,
    section_names: dict[str, str] | None = None,
    excluded: list[dict] | None = None,
    total_sections: int | None = None,
    version: str = "",
) -> str:
    """Строит автономный печатный HTML-отчёт проекта (без внешних скриптов и ресурсов)."""
    now_str = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    thumbs = thumbnails or {}
    a1 = _a1_rows(accepted_rows)
    q_rows = _flat_questions(questions_doc, section_names or {})

    n_acc = len(accepted_rows)
    n_all = total_sections if total_sections is not None else n_acc
    gray_areas = [s["gray_mm2"] for s in accepted_rows if s.get("gray_mm2") is not None]
    mean_gray = sum(gray_areas) / len(gray_areas) if gray_areas else None
    neuron_counts = [int(s["neurons"]) for s in accepted_rows if s.get("neurons") is not None]
    total_neurons = sum(neuron_counts) if neuron_counts else None
    if not accepted_rows:
        levels_span = "—"
    elif accepted_rows[0]["level"] == accepted_rows[-1]["level"]:
        levels_span = str(accepted_rows[0]["level"])
    else:
        levels_span = f"{accepted_rows[0]['level']} — {accepted_rows[-1]['level']}"

    age_parts = []
    if project.get("age_group"):
        age_parts.append(_AGE_RU.get(project["age_group"], project["age_group"]))
    if project.get("age_days") is not None:
        age_parts.append(f"P{project['age_days']} ({project['age_days']} дн.)")
    if project.get("age"):
        age_parts.append(str(project["age"]))
    age_text = "; ".join(age_parts) or "не указан"

    passport_items = [
        ("Животное", project.get("animal") or "—"),
        ("Вид", project.get("species") or "—"),
        ("Группа", project.get("group") or "—"),
        ("Пол", _SEX_RU.get(project.get("sex", ""), project.get("sex", "") or "неизвестно")),
        ("Возраст", age_text),
        ("Протокол", project.get("protocol") or "—"),
    ]
    passport_html = "".join(f"<dt>{escape(k)}</dt><dd>{escape(str(v))}</dd>" for k, v in passport_items)

    kpi_html = (
        '<div class="kpis">'
        f'<div class="kpi"><strong>{n_acc} из {n_all}</strong><span>принятых срезов</span></div>'
        f'<div class="kpi"><strong>{escape(levels_span)}</strong><span>диапазон сегментов</span></div>'
        + (f'<div class="kpi"><strong>{_fmt(mean_gray, 3)} мм²</strong><span>средняя площадь серого</span></div>' if mean_gray is not None else "")
        + (f'<div class="kpi"><strong>{_fmt(total_neurons, 0)}</strong><span>нейронов в сером ({len(neuron_counts)} ср.)</span></div>' if total_neurons is not None else "")
        + "</div>"
    )

    excl_html = ""
    if excluded:
        items = "".join(f"<li><strong>{escape(str(e.get('name') or ''))}</strong> — {escape(str(e.get('reason') or ''))}</li>" for e in excluded)
        excl_html = f'<div class="warn"><strong>Исключено из итогов ({len(excluded)}):</strong><ul>{items}</ul></div>'

    # Миниатюры карт принятых срезов
    cards_html = ""
    if accepted_rows:
        cards = []
        for s in accepted_rows:
            svg = thumbs.get(s["section"], "")
            order_prefix = f"{s['order']}. " if s.get("order") else ""
            meta_bits = [_STAIN_RU.get(s.get("stain", ""), s.get("stain", ""))]
            if s.get("gray_mm2") is not None:
                meta_bits.append(f"{_fmt(s['gray_mm2'], 2)} мм²")
            if s.get("neurons") is not None:
                meta_bits.append(f"{_fmt(s['neurons'], 0)} нейр.")
            cards.append(
                '<figure class="card">'
                f'<div class="thumb">{svg or "<span class=muted>нет превью</span>"}</div>'
                f'<figcaption><strong>{escape(order_prefix + s["name"])}</strong> <span class="badge">{escape(s["level"])}</span>'
                f'<div class="muted">{escape(" · ".join(meta_bits))}</div></figcaption></figure>'
            )
        cards_html = f'<h2>Карты принятых срезов</h2><div class="gallery">{"".join(cards)}</div>'

    chart_html = _a1_chart_svg(accepted_rows, a1)

    # Таблица A1
    a1_html = ""
    if a1:
        has_n = any(r["neurons"] is not None for r in a1)
        has_a = any(r["area_mm2"] is not None for r in a1)
        rows_tr = []
        for r in a1:
            col = _A1_COLORS.get(r["group"], "#888888")
            rows_tr.append(
                f"<tr><td>{escape(r['name'])}</td><td><strong>{escape(r['level'])}</strong></td>"
                f'<td><i class="sw" style="background:{col}"></i>{escape(r["group"])}</td>'
                + (f"<td>{_fmt(r['neurons'], 0)}</td>" if has_n else "")
                + (f"<td>{_fmt(r['area_mm2'], 3)}</td>" if has_a else "")
                + (f"<td>{_fmt(r['density'], 1)}</td>" if (has_n and has_a) else "")
                + f"<td>{_fmt(r['share'] * 100.0 if r['share'] is not None else None, 1)} %</td></tr>"
            )
        a1_html = (
            "<h2>Крупные области (A1)</h2><div class=tbl><table><thead><tr>"
            "<th>Срез</th><th>Сегмент</th><th>Область</th>"
            + ("<th>Нейронов</th>" if has_n else "")
            + ("<th>Площадь, мм²</th>" if has_a else "")
            + ("<th>Плотность, на мм²</th>" if (has_n and has_a) else "")
            + "<th>Доля серого</th></tr></thead>"
            f"<tbody>{''.join(rows_tr)}</tbody></table></div>"
        )

    # Таблица A2–A3
    lam_html = ""
    if accepted_rows:
        seen_regs = [reg for reg in ORDER if any(any(c["region"] == reg for c in (s.get("regions") or [])) for s in accepted_rows)]
        has_d = any(c.get("density") is not None for s in accepted_rows for c in (s.get("regions") or []))
        has_n = any(c.get("neurons") is not None for s in accepted_rows for c in (s.get("regions") or []))
        has_a = any(c.get("area_mm2") is not None for s in accepted_rows for c in (s.get("regions") or []))
        mkey = "density" if has_d else "neurons" if has_n else "area_mm2" if has_a else "share"
        mtitle = summary.METRICS[mkey]
        head_cells = "".join(f'<th><i class="sw" style="background:{report.COLORS.get(r, "#888")}"></i>{escape(r)}</th>' for r in seen_regs)
        body_tr = []
        for s in accepted_rows:
            rmap = {c["region"]: c for c in (s.get("regions") or [])}
            cells = []
            for reg in seen_regs:
                c = rmap.get(reg)
                v = c.get(mkey) if c else None
                if v is None:
                    txt = ""
                elif mkey == "share":
                    txt = f"{_fmt(v * 100.0, 1)}%"
                elif mkey == "area_mm2":
                    txt = _fmt(v, 3)
                elif mkey == "density":
                    txt = _fmt(v, 1)
                else:
                    txt = _fmt(v, 0)
                cls = ' class="hand"' if (c and c.get("manual")) else ""
                cells.append(f"<td{cls}>{escape(txt)}</td>")
            order_prefix = f"{s['order']}. " if s.get("order") else ""
            body_tr.append(f"<tr><td>{escape(order_prefix + s['name'])}</td><td><strong>{escape(s['level'])}</strong></td>{''.join(cells)}</tr>")
        lam_html = (
            f"<h2>Пластины и ядра (A2–A3): {escape(mtitle)}</h2>"
            f"<div class=tbl><table><thead><tr><th>Срез</th><th>Сегмент</th>{head_cells}</tr></thead>"
            f"<tbody>{''.join(body_tr)}</tbody></table></div>"
            '<p class="muted">Подчёркнуты области, границы которых правил человек. Полные данные по всем метрикам доступны в файле XLSX / CSV.</p>'
        )

    # Таблица серии
    ser_html = ""
    if series_rows:
        dist = distance_mm or {}
        trs = []
        for idx, r in enumerate(series_rows, start=1):
            iv = r.get("interval")
            iv_s = f"{iv[0]}–{iv[1]}" if isinstance(iv, (list, tuple)) and len(iv) == 2 else "—"
            d_mm = dist.get(r.get("section", ""))
            trs.append(
                f"<tr><td>{idx}</td><td>{escape(r.get('name', ''))}</td>"
                f"<td>{_fmt(d_mm, 2) if d_mm is not None else '—'}</td>"
                f"<td>{escape(r.get('own') or '—')}</td>"
                f"<td><strong>{escape(r.get('joint') or '—')}</strong></td>"
                f"<td>{escape(iv_s)}</td>"
                f"<td>{escape(r.get('accepted') or '—')}</td></tr>"
            )
        ser_html = (
            "<h2>Серия срезов</h2><div class=tbl><table><thead><tr>"
            "<th>№</th><th>Срез</th><th>Координата, мм</th><th>По срезу</th><th>В серии</th><th>90% интервал</th><th>Принято</th>"
            f"</tr></thead><tbody>{''.join(trs)}</tbody></table></div>"
        )

    # Мышечные пулы
    pools_html = ""
    if pools_rows:
        trs = []
        for p in pools_rows:
            wide_cell = f"{p['wide_total']} ({p['wide_left']}/{p['wide_right']})" if p.get("has_wide", True) else "—"
            trs.append(
                f"<tr><td>{escape(str(p.get('section_name') or ''))}</td><td>{escape(str(p.get('level') or ''))}</td>"
                f"<td>{escape(str(p.get('source_title') or ''))}</td><td>{escape(str(p.get('muscle_title') or ''))}</td><td>{escape(str(p.get('group_title') or ''))}</td>"
                f"<td>{p['core_total']} ({p['core_left']}/{p['core_right']})</td>"
                f"<td>{wide_cell}</td></tr>"
            )
        pools_html = (
            "<h2>Нейроны по мышечным пулам</h2><div class=tbl><table><thead><tr>"
            "<th>Срез</th><th>Сегмент</th><th>Источник</th><th>Мышца</th><th>Группа</th><th>Ядро 50% (Л/П)</th><th>Зона 90% (Л/П)</th>"
            f"</tr></thead><tbody>{''.join(trs)}</tbody></table></div>"
        )

    # Вопросы эксперта
    q_html = ""
    if q_rows:
        trs = [
            f"<tr><td>{escape(q['scope'])}</td><td>{escape(q['prompt'])}</td><td>{escape(q['status'])}</td>"
            f"<td>{escape(q['answer'] or '—')}</td><td>{escape(q['note'] or '')}</td><td>{escape(q['author'] or '—')}</td></tr>"
            for q in q_rows
        ]
        q_html = (
            "<h2>Вопросы эксперта</h2><div class=tbl><table><thead><tr>"
            "<th>Срез</th><th>Вопрос</th><th>Статус</th><th>Ответ</th><th>Примечание</th><th>Автор</th>"
            f"</tr></thead><tbody>{''.join(trs)}</tbody></table></div>"
        )

    note_html = f"<p class=note>{escape(project['note'])}</p>" if project.get("note") else ""

    css = (
        'body{font:15px/1.5 "Segoe UI",system-ui,sans-serif;color:#1b262c;background:#fff;max-width:1180px;margin:0 auto;padding:24px 18px}'
        "h1{font-size:26px;margin:0 0 6px}h2{font-size:18px;margin:28px 0 10px;border-bottom:1px solid #d9e2e6;padding-bottom:4px}"
        ".meta{color:#55656c;font-size:13px;margin:0 0 14px}"
        ".passport{display:grid;grid-template-columns:max-content 1fr max-content 1fr max-content 1fr;gap:6px 18px;background:#f5f9fa;border:1px solid #dce6e9;border-radius:6px;padding:12px 16px;margin:0 0 16px}"
        ".passport dt{font-weight:600;color:#41535c}.passport dd{margin:0}"
        ".kpis{display:grid;grid-template-columns:repeat(auto-fit,minmax(180px,1fr));gap:12px;margin:0 0 18px}"
        ".kpi{border:1px solid #dce6e9;border-radius:6px;padding:10px 14px;background:#fbfdfd}"
        ".kpi strong{display:block;font-size:20px;color:#0f5c6e}.kpi span{font-size:13px;color:#55656c}"
        ".warn{background:#fff5d6;border:1px solid #d9b44a;border-radius:6px;padding:10px 14px;margin:0 0 16px}"
        ".note{background:#f5f9fa;border-left:3px solid #0f5c6e;padding:8px 12px;margin:0 0 16px}"
        ".gallery{display:grid;grid-template-columns:repeat(auto-fill,minmax(195px,1fr));gap:12px}"
        ".card{margin:0;border:1px solid #dce6e9;border-radius:6px;padding:8px;break-inside:avoid}"
        ".thumb{display:flex;align-items:center;justify-content:center;background:#fafcfd;border-radius:4px;min-height:126px}"
        ".thumb svg{max-width:100%;height:auto}.badge{display:inline-block;background:#e4f1f4;color:#0f5c6e;border-radius:4px;padding:0 6px;font-size:12px;font-weight:600}"
        ".chart-box{border:1px solid #dce6e9;border-radius:6px;padding:12px;background:#fbfdfd;break-inside:avoid}"
        ".chart-svg{width:100%;height:auto;display:block}.legend{display:flex;flex-wrap:wrap;gap:14px;margin-top:8px;font-size:13px}"
        ".leg-item i,.sw{display:inline-block;width:11px;height:11px;border-radius:2px;margin-right:5px;vertical-align:-1px;border:1px solid rgba(0,0,0,.2)}"
        ".tbl{overflow-x:auto}table{border-collapse:collapse;width:100%;font-variant-numeric:tabular-nums;font-size:13.5px}"
        "th,td{text-align:left;padding:6px 10px;border-bottom:1px solid #e4ecef}th{background:#f1f6f8;font-weight:600;white-space:nowrap}"
        "td.hand{text-decoration:underline;text-decoration-color:#c2185b;text-underline-offset:2px}"
        ".muted{color:#5e6f77;font-size:12.5px}footer{margin-top:32px;padding-top:10px;border-top:1px solid #dce6e9;font-size:12.5px;color:#5e6f77}"
        "@media print{body{padding:0;max-width:none}.tbl{overflow:visible}h2{page-break-after:avoid}}"
    )

    return (
        "<!doctype html><html lang='ru'><head><meta charset='utf-8'>"
        f"<title>Отчёт проекта: {escape(project.get('name', ''))}</title>"
        f"<style>{css}</style></head><body>"
        f"<h1>{escape(project.get('name', ''))}</h1>"
        f"<p class='meta'>Отчёт сформирован SpinalAtlas {escape(version)} · {escape(now_str)}</p>"
        f"<dl class='passport'>{passport_html}</dl>"
        f"{note_html}{kpi_html}{excl_html}"
        f"{cards_html}{chart_html}{a1_html}{lam_html}{ser_html}{pools_html}{q_html}"
        f"<footer><p>Источник границ пластин: {escape(figure.DEFAULT_ATLAS)}.</p>"
        "<p>Отчёт является автономным файлом HTML и не требует подключения к сети.</p></footer>"
        "</body></html>"
    )
