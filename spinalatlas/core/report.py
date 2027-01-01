"""Отчёт HTML одним файлом: картинки встроены, интернет не нужен."""
from __future__ import annotations

import base64
from html import escape

import cv2
import numpy as np

from .segments import CAT

BASE_CSS = ('body{font:16px/1.5 "Segoe UI",sans-serif;color:#222;background:#fff;max-width:1160px;margin:0 auto;padding:24px 16px}'
            'h1{font-size:26px;margin:0 0 4px}h2{font-size:19px;margin:34px 0 8px}.lead{font-size:18px;margin:0 0 18px}'
            'img{width:100%;height:auto;display:block;border:1px solid #ddd}figure{margin:0 0 14px}figcaption{font-size:14px;color:#444;margin-top:6px}'
            '.warn{background:#fff4d6;border:1px solid #d9b44a;padding:10px 14px;margin:0 0 18px}'
            '.three{display:grid;grid-template-columns:repeat(auto-fit,minmax(300px,1fr));gap:16px}'
            'table{border-collapse:collapse;font-variant-numeric:tabular-nums}th,td{text-align:left;padding:5px 18px 5px 0;border-bottom:1px solid #e3e3e3}'
            'th{font-weight:600;font-size:14px}td i{display:inline-block;width:14px;height:14px;margin-right:8px;vertical-align:-2px;border:1px solid #777}li{margin-bottom:6px}')

COLORS = {"I": "#4c9be8", "II": "#9fd0f5", "III": "#2f7f6f", "IV": "#8fd3b6", "V": "#d9c94f", "VI": "#e8a13a", "VII": "#d8d2c4",
          "VIII": "#c98bb9", "IX": "#c0392b", "X": "#7d6bb3", "CN": "#8c5a2b", "IML": "#5f7d3a", "IMM": "#3a5f7d",
          "CCN": "#b5793f", "CDN": "#d98880", "CoN": "#7b241c", "ON": "#e84393", "SPN": "#9aa83a", "DGC": "#a99be0", "LCN": "#444444", "?": "#888888"}
FULL = {"CN": "ядро Кларка", "IML": "промежуточно-латеральное ядро", "IMM": "промежуточно-медиальное ядро",
        "CCN": "центральное шейное ядро", "CDN": "центродорсальное ядро", "CoN": "комиссуральное ядро", "ON": "ядро Онуфа",
        "SPN": "сакральное парасимпатическое ядро", "DGC": "дорсальная серая спайка", "LCN": "латеральное шейное ядро", "?": "в атласе не подписано"}
PART = {"R": "ростральная часть", "M": "средняя часть", "C": "каудальная часть"}


def _profile(data: dict) -> str:
    """A revised peak and the original mass refer to different profiles."""
    check = data.get("profile_check")
    if (data.get("version") != 3 or not isinstance(check, dict)
            or data.get("status") not in ("review", "research_only") or data.get("segment") not in CAT):
        return ""
    before, shape, after = check.get("before"), check.get("shape"), check.get("after")
    if (not all(isinstance(s, str) and s in CAT for s in (before, shape, after))
            or not isinstance(check.get("review"), bool) or data.get("baseline", after) != after):
        return ""
    mass = data.get("mass_within_1_baseline")
    weight = (f" До поправки на {before} и его соседей приходилось {int(mass * 100 + 0.5)} % веса."
              if type(mass) in (float, int) and 0 <= mass <= 1 else "")
    caution = " Сверьте контуры и отдел спинного мозга." if check["review"] else ""
    return (f"<p><strong>Проверка профиля.</strong> Пик до поправки {before}, по нормированной форме {shape}, "
            f"пик после поправки {after}.{weight}{caution}</p>")


def _ventral(data: dict) -> str:
    """A missing or malformed probe must not turn into a reassuring statement."""
    check = data.get("ventral")
    if data.get("version") not in (2, 3) or not isinstance(check, dict):
        return ""
    before, probes = check.get("before"), check.get("probes")
    changed, review = check.get("changed"), check.get("review")
    if (not isinstance(before, str) or before not in CAT or not isinstance(probes, list) or len(probes) not in (0, 2)
            or any(not isinstance(s, str) or s not in CAT for s in probes)
            or not isinstance(changed, bool) or not isinstance(review, bool)):
        return ""
    shifts = f"сужение {probes[0]}, расширение {probes[1]}" if probes else "при сдвиге получить оценки не удалось"
    outcome = "Дополнительная оценка изменилась." if changed else "Дополнительная оценка сохранилась."
    caution = " Проверьте обводку." if review else ""
    return ("<p><strong>Вентральные рога.</strong> На нормированной маске проверили чувствительность к изменению границ "
            f"при неизменном весовом профиле. До проверки {before}, {shifts}. {outcome}{caution}</p>")


def research(level: dict) -> str:
    """Keep the original conclusion and display the independent estimate separately."""
    data = level.get("research")
    if not isinstance(data, dict):
        return ""
    ver = data.get("version") or 0
    if level.get("refused") and ver < 4:
        return ""
    name = data.get("segment")
    base_title = "Дополнительная оценка (по серому веществу)" if data.get("mode") == "gm_only" else "Дополнительная оценка"
    title = base_title + (f" — {escape(str(name))}" if name else " недоступна")
    message = escape(str(data.get("message", "")))
    if name:
        if level.get("refused"):
            status = "Основная карта не построена (отказ)."
        else:
            agrees = name == level.get("best_segment")
            status = "Совпадает с основной оценкой." if agrees else "Расходится с основной оценкой."
        interval = data.get("interval")
        if ver >= 4 and isinstance(interval, list) and len(interval) == 2:
            m1 = data.get("mass_within_1")
            m_txt = f", ±1 сегмент: {int(round(m1 * 100))} %" if isinstance(m1, (int, float)) else ""
            status += f" Интервал 90 %: {escape(str(interval[0]))}–{escape(str(interval[1]))}{m_txt}."
        message = f"{status} {message}".strip()
        if other := data.get("alternative"):
            message += f" Пограничная гипотеза — {escape(str(other))}."
        message += " Расчёт исследовательский. Построение карты и заданные человеком ограничения сохранены."
    css = ' class="warn"' if data.get("status") in ("review", "refused") else ""
    probes = (_profile(data) + _ventral(data)) if (name and ver < 4) else ""
    return f"<section{css}><h2>{title}</h2><p>{message}</p>{probes}</section>"


def _bgr(h: str):
    return tuple(int(h[i:i + 2], 16) for i in (5, 3, 1))


def _img(a: np.ndarray, alt: str) -> str:
    ok, b = cv2.imencode(".jpg", a, [cv2.IMWRITE_JPEG_QUALITY, 88])
    return f'<img alt="{escape(alt)}" src="data:image/jpeg;base64,{base64.b64encode(b).decode()}">'


def _draw(v, p, z, color, w):
    for g in getattr(p, "geoms", [p]):
        if g.geom_type == "Polygon":
            cv2.polylines(v, [np.round(np.array(g.exterior.coords) * z).astype(np.int32)], True, color, w, cv2.LINE_AA)


def _names(v, regs, z):
    for r in regs:
        g = max(getattr(r["polygon"], "geoms", [r["polygon"]]), key=lambda q: q.area)
        c = g.representative_point()
        size = cv2.getTextSize(r["name"], 0, 0.5, 1)[0]
        at = (int(c.x * z - size[0] / 2), int(c.y * z + size[1] / 2))
        cv2.putText(v, r["name"], at, 0, 0.5, (255, 255, 255), 4, cv2.LINE_AA)
        cv2.putText(v, r["name"], at, 0, 0.5, (0, 0, 0), 1, cv2.LINE_AA)


def ru(v: float | None, digits: int) -> str:
    return "—" if v is None else f"{v:.{digits}f}".replace(".", ",")


def pos_name(i: str) -> str:
    s, p = i.split("_")
    return f"{s}, {PART[p]}"


TURN = {1: "на 90° против часовой стрелки", 2: "на 180°", 3: "на 90° по часовой стрелке"}


AGE_HINT = {("", "young"): "Серого вещества больше, чем бывает у взрослой кошки. Если это котёнок или другой детёныш, укажите возраст животного и пересчитайте: без него сегмент чаще всего назван неверно.",
            ("adult", "young"): "Указано взрослое животное, но доля серого вещества больше подходит детёнышу. Проверьте возраст.",
            ("young", "adult"): "Указан детёныш, но доля серого вещества больше подходит взрослому животному. Проверьте возраст: если он неверен, неверен и сегмент."}


def told(res: dict) -> str:
    """Что задал человек и на что обратить внимание. В обычном отчёте пусто."""
    L, out = res["level"], []
    if "limit" in L:
        a, b = L["limit"]
        out.append(f"Выбор сегмента ограничен человеком: {a if a == b else f'от {a} до {b}'}. Без этого ограничения программа выбрала бы {L['unlimited']['best_segment']} "
                   f"(вместе с соседними сегментами {100 * L['unlimited']['mass_within_1']:.0f} %). Вероятности ниже посчитаны внутри ограничения.")
    if "position" in res:
        out.append(f"Карта построена по варианту, который выбрал человек: {pos_name(res['position'])}. Сомнительными отмечены места, где другие варианты дают иное.")
    out += [f"{d}." for d in res.get("doubts", [])]
    if seems := L.get("age", {}).get("seems"):
        out.append(AGE_HINT[L["age"].get("group", ""), seems])
    if "turn_hint" in res:
        out.append(f"Проверьте поворот снимка: по форме серого вещества срез больше похож на атлас, если повернуть его ещё {TURN[res['turn_hint']]}.")
    return "".join(f'<p class="warn" style="background:#fff4d6;border:1px solid #d9b44a;padding:10px 14px">{escape(t)}</p>\n' for t in out)


def _promise(cal: dict) -> str:
    return (f"Проценты сегмента подобраны на {cal['sections']} сечениях другой кошки (3D-модель Harnie): там программа в среднем обещала {100 * cal['promised_within_1']:.0f} % на сегмент с соседними, "
            f"и верно было {100 * cal['kept_within_1']:.0f} %. Это одна кошка, на вашем животном может быть иначе.")


def _share(L: dict, cfg: dict) -> str:
    """Как в расчёт вошла доля серого вещества."""
    age = L.get("age", {})
    if age.get("group") == "young":
        return (f"Возраст учтён: детёныш. Серого вещества относительно белого ожидается в {ru(float(np.exp(age['log_shift'])), 1)} раза больше, чем в атласе взрослой кошки. "
                "Поправка одна для всех детёнышей и проверена на четырёх котятах от 1 до 35 дней. У новорождённых серого вещества ещё больше, и сегмент у них определяется хуже.")
    if age.get("group") == "adult":
        return f"Возраст учтён: взрослое животное. Отношение серого вещества к белому сравнивается с атласом взрослой кошки, обычное расхождение между кошками — в {ru(float(np.exp(age['log_sd'])), 2)} раза."
    if "measure" in L["calibration"]:
        return f"Возраст животного не указан, поэтому доля серого вещества учитывается слабо: разброс {ru(cfg['level']['fraction_log_sd'], 2)} измерен на девяти животных, сегмент которых известен из имён файлов."
    return f"Поправка на долю серого вещества использует допущение о разбросе между животными ({cfg['level']['fraction_log_sd']}), он не измерен."


def build(out, cfg, res, reg, img, s, maps, traced, names, lab, agree, at) -> str:
    z = 1100 / img.shape[1]
    base = cv2.resize(img, None, fx=z, fy=z, interpolation=cv2.INTER_AREA)
    size = base.shape[1::-1]
    up = lambda m: cv2.resize(m, size, interpolation=cv2.INTER_NEAREST)
    ys, xs = np.where(up(s["gm"]) > 0)
    crop = np.s_[max(0, ys.min() - 15):ys.max() + 15, max(0, xs.min() - 15):xs.max() + 15]

    contour = base.copy()
    for m, c in ((s["cord"], (40, 40, 220)), (s["gm"], (60, 170, 0))):
        cs, _ = cv2.findContours(up(m), cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)
        cv2.drawContours(contour, cs, -1, c, 2, cv2.LINE_AA)
    a, c = np.radians(res["tilt_deg"]), np.array(res["canal_px"]) * z
    d = np.array([-np.sin(a), np.cos(a)]) * 2000
    cv2.line(contour, tuple(np.round(c - d).astype(int)), tuple(np.round(c + d).astype(int)), (220, 140, 0), 1, cv2.LINE_AA)
    cv2.drawMarker(contour, tuple(np.round(c).astype(int)), (220, 60, 0), cv2.MARKER_CROSS, 22, 2)

    color = np.zeros((*lab.shape, 3), np.uint8)
    for i, n in enumerate(names):
        color[lab == i] = _bgr(COLORS[n])
    color, inside, unsure = up(color), up(s["gm"]) > 0, up(((agree < cfg["min_agreement"]) & (s["gm"] > 0)).astype(np.uint8)) > 0
    best = base.copy()
    best[inside] = (0.45 * best + 0.55 * color)[inside].astype(np.uint8)
    yy, xx = np.indices(unsure.shape)
    best[unsure & ((xx + yy) % 8 < 3)] = (70, 70, 70)
    for r in maps[traced[0]]:
        _draw(best, r["polygon"], z, (20, 20, 20), 1)
    _names(best, maps[traced[0]], z)

    variants = []
    for i in traced:
        v = base.copy()
        for r in maps[i]:
            _draw(v, r["polygon"], z, (30, 30, 200), 2)
        _names(v, maps[i], z)
        variants.append(v[crop])

    pct = lambda v: f"{100 * v:.0f} %"
    L = res["level"]
    if L["refused"]:
        z = L.get("zone")
        seen = f", но отдел виден: {z['name']} ({pct(z['mass'])})" if z else ""
        verdict = f"Сегмент уверенно не определён{seen}. Вероятнее других {L['best_segment']}, но на него и соседние сегменты приходится только {pct(L['mass_within_1'])}."
    else:
        verdict = (f"Предварительный сегмент — {L['best_segment']} плюс-минус один. Модель даёт этому {pct(L['mass_within_1'])}, "
                   + ("на другой кошке такие проценты в среднем сбывались, см. ограничения." if "promised_within_1" in L["calibration"] else "но на проверочных срезах такие оценки оправдывались слабее, см. ограничения."))
    top = sorted(L["segments"].items(), key=lambda x: -x[1])[:6]
    seg_rows = "".join(f"<tr><td>{k}<td>{pct(v)}<td>{pct(L['shape_only'][k])}" for k, v in top)
    cand = ""
    for i, v in zip(traced, variants):
        q = [reg[f"{i}_{sd}"] for sd in ("left", "right")]
        cand += (f"<figure>{_img(v, pos_name(i))}<figcaption><b>{pos_name(i)}</b>: вероятность {pct(L['positions'][i])}, вес на карте {pct(res['weights'][i])}. "
                 f"Совпадение контуров (Dice) {min(x['contour_dice'] for x in q):.2f}, изгиб сверх аффинного: медиана {100 * max(x['bend_median'] for x in q):.1f} %, "
                 f"наибольший {100 * max(x['bend_max'] for x in q):.0f} % ширины половины бабочки.</figcaption></figure>")
    reg_rows = "".join(f"<tr><td><i style='background:{COLORS[r['name']]}'></i>{r['name']}{' — ' + FULL[r['name']] if r['name'] in FULL else ''}<td>{100 * r['area']:.1f} %{'<td>' + ru(r['area_mm2'], 3) if 'area_mm2' in r else ''}<td>{pct(r['sure'])}" for r in res["regions"])
    drafts = sorted({r["status"] for i in traced for r in maps[i]})
    cal = L["calibration"]
    notes = [("Серое вещество обведено человеком. " if "auto_contour_dice" in res else "Внешний контур, бабочка и канал найдены на снимке. ") + "Все внутренние границы перенесены из атласа по форме контура, на самом снимке они не подтверждены.",
             f"Обводка пластин в атласе: {'; '.join(drafts)}.",
             "Масштаб снимка неизвестен, поэтому размеры в микрометрах не приводятся." if not cfg["um_per_px"] else f"Масштаб: {cfg['um_per_px']} мкм/пиксель.",
             _promise(cal) if "promised_within_1" in cal else f"Вероятности сегмента откалиброваны всего на 7 срезах L1–L7 одного животного (Рексед, 1954). При проверке по одному верный сегмент получал в среднем {pct(np.mean(cal['held_out_true_segment']))}, вместе с соседними {pct(np.mean(cal['held_out_within_1']))}. Для других отделов калибровки нет.",
             _share(L, cfg),
             "Атлас построен по одной кошке. Уверенная часть карты — это согласие вариантов уровня (сегмента и его части) между собой, а не доказанная точность границы."]
    if res["higher_but_not_traced"]:
        notes.insert(1, "Вероятнее некоторых показанных вариантов, но без оцифрованных пластин: " + ", ".join(f"{pos_name(i)} ({pct(L['positions'][i])})" for i in res["higher_but_not_traced"]) + ".")
    if any(r["virtual_border"] for i in traced for r in maps[i]):
        notes.append("Часть границ рядом с ядром Кларка условная: в атласе они не проведены.")
    if cfg.get("note"):
        notes.append(cfg["note"])
    html = f"""<!DOCTYPE html><html lang="ru"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>{escape(cfg['id'])}: карта пластин</title>
<style>body{{font:16px/1.5 "Segoe UI",sans-serif;color:#222;background:#fff;max-width:1120px;margin:0 auto;padding:24px 16px}}h1{{font-size:26px;margin:0 0 4px}}h2{{font-size:19px;margin:34px 0 8px}}
.lead{{font-size:18px;margin:0 0 18px}}img{{width:100%;height:auto;display:block;border:1px solid #ddd}}figure{{margin:0}}figcaption{{font-size:14px;color:#444;margin-top:6px}}
.warn{{background:#fff4d6;border:1px solid #d9b44a;padding:10px 14px;margin:0 0 18px}}.three{{display:grid;grid-template-columns:repeat(auto-fit,minmax(300px,1fr));gap:16px}}table{{border-collapse:collapse;font-variant-numeric:tabular-nums}}th,td{{text-align:left;padding:5px 18px 5px 0;border-bottom:1px solid #e3e3e3}}
th{{font-weight:600;font-size:14px}}td i{{display:inline-block;width:14px;height:14px;margin-right:8px;vertical-align:-2px;border:1px solid #777}}li{{margin-bottom:6px}}</style>
<h1>{escape(cfg['id'])}: сегмент среза и карта пластин</h1>
<p class="lead">{verdict} Варианты согласны между собой на {pct(res['sure_share'])} площади серого вещества.</p>
{told(res)}{f'<p class="warn">{escape(cfg["level"]["validation"])}</p>' if cfg["level"].get("validation") else ''}{research(L)}
<h2>Карта пластин и ядер</h2><figure>{_img(best[crop], 'Карта пластин')}<figcaption>Цвет — {'метка из варианта, выбранного человеком' if 'position' in res else f'метка с наибольшим весом по {len(traced)} вариантам уровня'}. Штриховка — зоны, где за метку меньше {pct(cfg['min_agreement'])} веса. Тонкие линии и подписи — лучший вариант, {pos_name(traced[0])}.</figcaption></figure>
<table><tr><th>Область<th>Доля серого вещества{'<th>Площадь, мм²' if 'gray_mm2' in res else ''}<th>Уверенная часть{reg_rows}</table>
<h2>Что найдено на снимке</h2><figure>{_img(contour, 'Контуры')}<figcaption>Красный — внешний контур, зелёный — серое вещество, синий — канал и срединная линия. Серое вещество занимает {100 * res['fraction']:.1f} % среза, наклон оси {res['tilt_deg']:.1f}°, симметрия половин {res['symmetry']:.2f}.</figcaption></figure>
<h2>Сегмент</h2><table><tr><th>Сегмент<th>Вероятность<th>Только по форме{seg_rows}</table><p>По левой половине {L['by_side']['left']}, по правой {L['by_side']['right']}.</p>
<h2>Варианты совмещения ({len(traced)})</h2><div class="three">{cand}</div>
<h2>Ограничения</h2><ul>{''.join(f'<li>{escape(n)}' for n in notes)}</ul></html>"""
    p = out / "report.html"
    p.write_text(html, encoding="utf-8")
    return str(p)


def candidate_measurements(res: dict) -> str:
    """По каждой позиции — свой счёт и своя площадь. Пропущенная область отличается от нулевого счёта."""
    main = res["measurement_position"]
    scaled = "gray_mm2" in res
    intro = (f"<p>Подсчёт и площадь взяты по одной карте ({escape(pos_name(main))}). "
             "Веса вариантов используются для оценки согласия меток.</p>")
    if not scaled:
        intro += "<p>Масштаб неизвестен. Площадь в мм² и плотность не рассчитаны.</p>"
    if not res["candidate_regions"]:
        return intro
    tables = {main: res["regions"], **res["candidate_regions"]}
    columns = {i: {q["region"]: q for q in rows} for i, rows in tables.items()}
    head = "".join(f"<th>{escape(pos_name(i))}" for i in columns)
    units = "профили / площадь в мм² / плотность на мм²" if scaled else "профили / доля серого вещества"
    body = []
    for name in dict.fromkeys(n for col in columns.values() for n in col):
        cells = []
        for col in columns.values():
            if name not in col:
                cells.append("<td>—")
                continue
            q = col[name]
            size = f"{ru(q['area_mm2'], 4)} / {ru(q['density_per_mm2'], 1)}" if scaled else f"{ru(100 * q['area_share'], 2)} %"
            cells.append(f"<td>{q['neurons']} / {size}")
        body.append(f"<tr><td>{escape(name)}{''.join(cells)}")
    return (intro + f"<h2>Разброс по позициям</h2><p>Первой показана основная карта. В ячейках {units}. "
            f"Прочерк означает отсутствие области на карте.</p><div style='overflow:auto'><table><tr><th>Область{head}{''.join(body)}</table></div>")


def edited(out, cfg, res, img, gray, made) -> str:
    """Отчёт карты, границы которой правил человек: видно, что провёл он, а что перенесла программа."""
    z = 1100 / img.shape[1]
    v = cv2.resize(img, None, fx=z, fy=z, interpolation=cv2.INTER_AREA)
    fill = v.copy()
    for r in made["regions"]:
        p = r["polygon"]
        cv2.fillPoly(fill, [np.round(np.array(ring.coords) * z).astype(np.int32) for ring in (p.exterior, *p.interiors)], _bgr(COLORS[r["name"]]))
    v = cv2.addWeighted(v, 0.45, fill, 0.55, 0)
    for b in sorted(made["borders"], key=lambda b: b["origin"] == "manual"):
        cv2.polylines(v, [np.round(b["line"] * z).astype(np.int32)], False, (91, 24, 194) if b["origin"] == "manual" else (20, 20, 20), 3 if b["origin"] == "manual" else 1, cv2.LINE_AA)
    _draw(v, gray, z, (60, 170, 0), 2)
    _names(v, made["regions"], z)
    x0, y0, x1, y1 = (int(t * z) for t in gray.bounds)
    v = v[max(0, y0 - 15):y1 + 15, max(0, x0 - 15):x1 + 15]
    pct = lambda t: "—" if t is None else f"{100 * t:.0f} %"
    mm, cells, m = "gray_mm2" in res, "neurons" in res, res["manual"]
    details = (f"<p>Учтено {res['neurons']} профилей. К областям отнесено {res['assigned']}, без области внутри серого вещества "
               f"{res['unassigned']}, вне контура {res['outside']}. Доля уверенных среди отнесённых — {pct(res['sure_share'])}.</p>"
               + candidate_measurements(res)) if cells else ""
    rows = "".join(f"<tr><td><i style='background:{COLORS[r['name']]}'></i>{r['name']}{' — ' + FULL[r['name']] if r['name'] in FULL else ''}<td>{'правил человек' if r['manual'] else 'программа'}<td>{100 * r['area']:.1f} %"
                   + (f"<td>{ru(r['area_mm2'], 3)}" if mm else "") + (f"<td>{r['neurons']}" if cells else "") + (f"<td>{ru(r['density_per_mm2'], 0)}" if mm and cells else "") + f"<td>{pct(r['sure'])}" for r in res["regions"])
    L = res["level"]
    html = f"""<!DOCTYPE html><html lang="ru"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>{escape(cfg['id'])}: карта с правкой границ</title>
<style>{BASE_CSS}</style>
<h1>{escape(cfg['id'])}: карта пластин с правкой границ</h1>
<p class="lead">Границы правил человек: {escape(m['author'] or 'имя не указано')}. Вручную проведено {pct(m['share'])} длины границ, остальные перенесены из атласа программой.</p>
{told(res)}{research(L)}<figure>{_img(v, 'Карта пластин с правкой границ')}<figcaption>Толстые линии провёл человек, тонкие перенесены из атласа. Зелёная линия — край серого вещества.</figcaption></figure>
<h2>Области</h2><table><tr><th>Область<th>Границы<th>Доля серого вещества{'<th>Площадь, мм²' if mm else ''}{'<th>Нейронов' if cells else ''}{'<th>Плотность, на мм²' if mm and cells else ''}<th>Согласны варианты программы{rows}</table>
{details}
<h2>Ограничения</h2><ul><li>Сегмент ({'не определён, ближе всего ' if L['refused'] else ''}{L['best_segment']}), контур{' и нейроны' if cells else ''} взяты из исходного расчёта {escape(m['base'])}.<li>Правка отражает суждение того, кто её сделал. Программа проверяет только то, что области замкнуты и подписаны.<li>Границы, которых человек не касался, по-прежнему предположение программы: они перенесены из атласа по форме контура.</ul></html>"""
    p = out / "report.html"
    p.write_text(html, encoding="utf-8")
    return str(p)


def neun(out, cfg, res, img, pts, rows, maps, traced, weights, gm) -> str:
    """Единый HTML-отчёт для NeuN с общей палитрой и оформлением report.py."""
    z = 1500 / img.shape[1]
    base = cv2.resize(img, None, fx=z, fy=z, interpolation=cv2.INTER_AREA)
    pale = cv2.addWeighted(base, 0.45, np.full_like(base, 255), 0.55, 0)
    color = {**COLORS, "вне серого вещества": "#000000"}
    for r in maps[traced[0]]:
        _draw(pale, r["polygon"], z, (60, 60, 60), 1)
    for p, r in zip(pts, rows):
        c = tuple(int(v * z) for v in p)
        bgr = _bgr(color.get(r["region"], "#000000"))
        cv2.circle(pale, c, 5, bgr, -1 if r["sure"] else 2, cv2.LINE_AA)
    _draw(pale, gm, z, (0, 140, 0), 2)
    _names(pale, maps[traced[0]], z)
    pct = lambda v: "—" if v is None else f"{100 * v:.0f} %"
    scale = "gray_mm2" in res
    mm = lambda t: "" if not scale else f"<td>{ru(t['area_mm2'], 3)}<td>{ru(t['density_per_mm2'], 0)}" if "area_mm2" in t else "<td>—<td>—"
    L = res["level"]
    seg = sorted(L["segments"].items(), key=lambda t: -t[1])[:5]
    tr = "".join(f"<tr><td><i style='background:{color.get(t['region'], '#888888')};border-radius:7px'></i>{t['region']}{' — ' + FULL[t['region']] if t['region'] in FULL else ''}"
                 f"<td>{t['neurons']}<td>{t['left']}<td>{t['right']}<td>{pct(t['area_share']) if t['region'] != 'вне серого вещества' else '—'}{mm(t)}<td>{pct(t['sure'])}" for t in res["regions"])
    figs = []
    for i, w in zip(traced, weights):
        v = base.copy()
        for r in maps[i]:
            _draw(v, r["polygon"], z, (30, 30, 200), 2)
        _names(v, maps[i], z)
        q = [res["registration"][f"{i}_{s}"] for s in ("left", "right")]
        figs.append(f"<figure>{_img(v, i)}<figcaption><b>{pos_name(i)}</b>: вероятность {pct(L['positions'][i])}, вес {pct(w)}, "
                    f"изгиб сверх аффинного: медиана {100 * max(k['bend_median'] for k in q):.1f} %, наибольший {100 * max(k['bend_max'] for k in q):.0f} % ширины половины.</figcaption></figure>")
    notes = "".join(f"<li>{escape(n)}" for n in cfg["notes"])
    said = told(res)
    z_info = f", отдел {L['zone']['name']}" if L.get("zone") else ""
    head = (f"Предварительный сегмент — {L['best_segment']} плюс-минус один." if not L["refused"] else f"Сегмент уверенно не определён{z_info}, ближе всего {L['best_segment']}.")
    html = f"""<!DOCTYPE html><html lang="ru"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>{escape(cfg['id'])}: нейроны по пластинам</title>
<style>{BASE_CSS}</style>
<h1>{escape(cfg['id'])}: нейроны по пластинам</h1>
<p class="lead">Учтено {res['neurons']} профилей, из них {res['assigned']} отнесено к областям, {res['unassigned']} без области внутри серого вещества, {res['outside']} вне контура. Доля уверенных среди отнесённых — {pct(res['sure_share'])}. {head}</p>
{said}{research(L)}<figure>{_img(pale, 'Нейроны по пластинам')}<figcaption>Каждая точка — нейрон, цвет — пластина. Кольцо вместо точки: варианты уровня расходятся, метка неуверенная. Зелёная линия — край серого вещества ({'обведён вручную' if res['auto_contour_dice'] is not None else 'найден автоматически'}), серые — границы лучшего варианта, {pos_name(traced[0])}. Снимок повёрнут дорсальной стороной вверх; какая сторона животного слева, неизвестно.</figcaption></figure>
<table><tr><th>Область<th>Нейронов<th>Слева<th>Справа<th>Доля площади{'<th>Площадь, мм²<th>Плотность, на мм²' if scale else ''}<th>Уверенная метка{tr}</table>
{candidate_measurements(res)}
<h2>Сегмент</h2><table><tr><th>Сегмент<th>Вероятность{''.join(f'<tr><td>{k}<td>{pct(v)}' for k, v in seg)}</table><p>По левой половине {L['by_side']['left']}, по правой {L['by_side']['right']}. Использована только форма: внешний контур среза обрезан.</p>
<h2>Варианты совмещения ({len(traced)})</h2><div class="three">{''.join(figs)}</div><h2>Ограничения</h2><ul>{notes}</ul><p>Таблица всех нейронов: neurons.csv рядом с отчётом.</p></html>"""
    p = out / "report.html"
    p.write_text(html, encoding="utf-8")
    return str(p)
