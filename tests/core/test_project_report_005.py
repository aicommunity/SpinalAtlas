"""Модульные тесты Step 3 (0.0.5): чистый OOXML-генератор xlsx.py и проектные отчёты project_report.py."""
from __future__ import annotations

import io
import json
import xml.etree.ElementTree as ET
import zipfile

from spinalatlas.core import project_report, xlsx

_NS = {"m": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}


def _parse_xlsx(blob: bytes) -> dict[str, list[list[str | float | bool | None]]]:
    """Разбирает OOXML .xlsx стандартным xml.etree и проверяет корректность структуры."""
    with zipfile.ZipFile(io.BytesIO(blob)) as z:
        names = set(z.namelist())
        for req in ("[Content_Types].xml", "_rels/.rels", "xl/workbook.xml", "xl/styles.xml", "xl/sharedStrings.xml"):
            assert req in names, f"отсутствует {req}"
        sst_root = ET.fromstring(z.read("xl/sharedStrings.xml"))
        strings = ["".join(t.text or "" for t in si.findall(".//m:t", _NS)) for si in sst_root.findall("m:si", _NS)]
        wb_root = ET.fromstring(z.read("xl/workbook.xml"))
        out: dict[str, list[list[str | float | bool | None]]] = {}
        for idx, sh in enumerate(wb_root.findall(".//m:sheet", _NS), start=1):
            title = sh.attrib["name"]
            sh_root = ET.fromstring(z.read(f"xl/worksheets/sheet{idx}.xml"))
            rows: list[list[str | float | bool | None]] = []
            for row_el in sh_root.findall(".//m:sheetData/m:row", _NS):
                vals: list[str | float | bool | None] = []
                for c_el in row_el.findall("m:c", _NS):
                    ctype = c_el.attrib.get("t")
                    v_el = c_el.find("m:v", _NS)
                    raw = v_el.text if v_el is not None else None
                    if raw is None:
                        vals.append(None)
                    elif ctype == "s":
                        vals.append(strings[int(raw)])
                    elif ctype == "b":
                        vals.append(raw == "1")
                    else:
                        vals.append(float(raw) if ("." in raw or "e" in raw or "E" in raw) else int(raw))
                rows.append(vals)
            out[title] = rows
        return out


def test_xlsx_writer_handles_cyrillic_types_nan_wide_cols_and_sheet_names():
    import numpy as np

    cols = [f"Колонка {i}" for i in range(1, 30)]  # > 26 -> AA, AB, AC
    row = [
        'Текст <с> & "кавычками"\x07\ufffe', 42, 3.14159, True, False, None,
        float("nan"), float("inf"), np.int64(7), np.float32(2.5), np.float32("nan"), np.bool_(True),
        *range(17),
    ]
    long_name = 'Срез "А"/длинное:имя*листа?[с]символами_1234567890'
    apos_name = "A" * 30 + "'extra"
    blob = xlsx.build_workbook([
        xlsx.Sheet(long_name, cols, [row]),
        xlsx.Sheet(long_name, ["А"], [["Б"]]),
        xlsx.Sheet(apos_name, ["Повтор"], [["Повтор"]]),
        xlsx.Sheet("History", ["X"], [[1]]),
    ])
    parsed = _parse_xlsx(blob)
    assert len(parsed) == 4
    for title in parsed:
        assert len(title) <= 31
        assert not title.endswith("'")
        assert title.casefold() != "history"
        assert not any(ch in title for ch in "\\/?*[]:")
    first_rows = list(parsed.values())[0]
    assert first_rows[0][0] == "Колонка 1" and first_rows[0][-1] == "Колонка 29"
    # None, nan, inf, np.float32(nan) пропускаются; numpy-скаляры пишутся типизированно
    assert first_rows[1][:8] == ['Текст <с> & "кавычками"', 42, 3.14159, True, False, 7, 2.5, True]
    # Проверка ECMA-376 sst/@count >= sst/@uniqueCount при повторяющихся строках
    with zipfile.ZipFile(io.BytesIO(blob)) as z:
        sst = ET.fromstring(z.read("xl/sharedStrings.xml"))
        assert int(sst.attrib["count"]) > int(sst.attrib["uniqueCount"])


def test_project_report_html_handles_nullable_fields_and_a1_central_color():
    project = {"id": "p1", "name": "Один срез", "animal": "K1", "species": "кошка"}
    accepted = [{
        "section": "s1", "name": "S1", "order": 1, "level": "L5", "stain": "myelin",
        "project": "Один срез", "animal": "K1", "animal_group": "", "job": "j1", "build": "0.0.5",
        "scaled": True, "gray_mm2": 3.0, "neurons": None, "regions": [
            {"region": "X", "group": "центральная область", "neurons": None, "area_mm2": 0.4, "share": 0.13, "density": None, "manual": False},
        ],
    }]
    html = project_report.build_html(
        project, accepted,
        questions_doc={"general": [{"id": "g1", "prompt": None, "answer": None, "note": None, "answered_by": None}], "sections": [{"section_uid": "u1", "status": None, "questions": [{"id": "q1", "prompt": "Q", "answer": None, "note": None}]}]},
        excluded=[{"name": None, "reason": "устарел"}],
        version="0.0.5",
    )
    assert "#7d6bb3" in html  # «центральная область» использует фиолетовый цвет, а не серый фолбэк
    assert "<strong>L5</strong>" in html and "L5 — L5" not in html


def test_project_report_xlsx_and_html_contain_all_sections(tmp_path):
    project = {
        "id": "p1", "uid": "u-proj", "name": "Кошка 14 (контроль)", "animal": "K14",
        "species": "кошка", "group": "контроль", "sex": "female", "age_group": "adult", "age_days": 365,
        "age": "взрослая", "protocol": "P-2026", "note": "Заметка <проверка>",
    }
    accepted = [
        {
            "section": "s1", "name": "L4_срез1", "order": 1, "level": "L4", "stain": "neun",
            "project": project["name"], "animal": "K14", "animal_group": "контроль",
            "job": "job1", "build": "0.0.5", "scaled": True, "gray_mm2": 4.25,
            "neurons": 210, "assigned": 195, "unassigned": 15, "outside": 12,
            "manual_share": 0.12, "author": "гистолог", "note": "Ок",
            "project_uid": "u-proj", "section_uid": "u-s1", "image_sha256": "aaa",
            "atlas_sha256": "bbb", "source_snapshot": "ccc", "conclusion_revision": 1,
            "age_source": "project", "age_group": "adult", "section_unassigned_area_share": 0.05,
            "regions": [
                {"region": "I", "group": "дорсальный рог", "neurons": 40, "area_mm2": 0.5, "share": 0.12, "density": 80.0, "manual": False, "sure": 0.9},
                {"region": "IX", "group": "вентральный рог", "neurons": 90, "area_mm2": 1.0, "share": 0.24, "density": 90.0, "manual": True, "sure": 0.95},
            ],
        },
        {
            "section": "s2", "name": "L5_срез2", "order": 2, "level": "L5", "stain": "neun",
            "project": project["name"], "animal": "K14", "animal_group": "контроль",
            "job": "job2", "build": "0.0.5", "scaled": True, "gray_mm2": 4.80,
            "neurons": 260, "assigned": 240, "unassigned": 20, "outside": 8,
            "manual_share": 0.0, "author": "гистолог", "note": "",
            "project_uid": "u-proj", "section_uid": "u-s2", "image_sha256": "ddd",
            "atlas_sha256": "bbb", "source_snapshot": "ccc", "conclusion_revision": 1,
            "age_source": "project", "age_group": "adult", "section_unassigned_area_share": 0.04,
            "regions": [
                {"region": "I", "group": "дорсальный рог", "neurons": 50, "area_mm2": 0.55, "share": 0.11, "density": 90.9, "manual": False, "sure": 0.92},
                {"region": "IX", "group": "вентральный рог", "neurons": 110, "area_mm2": 1.1, "share": 0.23, "density": 100.0, "manual": False, "sure": 0.96},
            ],
        },
    ]
    series_rows = [
        {"section": "s1", "name": "L4_срез1", "stain": "neun", "own": "L4", "joint": "L4", "interval": ["L4", "L4"], "accepted": "L4", "moved": False, "refused": False},
        {"section": "s2", "name": "L5_срез2", "stain": "neun", "own": "L5", "joint": "L5", "interval": ["L5", "L5"], "accepted": "L5", "moved": False, "refused": False},
    ]
    pools_rows = [
        {"section_name": "L5_срез2", "level": "L5", "source_title": "Пулы", "muscle_title": "Камбаловидная", "group_title": "Сгибатели", "chance": 0.9, "core_left": 5, "core_right": 6, "core_total": 11, "wide_left": 8, "wide_right": 9, "wide_total": 17},
    ]
    questions_doc = {
        "general": [{"id": "g1", "prompt": "Возраст подтверждён?", "answer": "Да, P365", "confidence": "high", "note": "", "answered_by": "гистолог"}],
        "sections": [{"section_uid": "u-s1", "status": "done", "questions": [{"id": "q1", "prompt": "Верный сегмент?", "answer": "L4", "confidence": "high", "note": "", "answered_by": "гистолог"}]}],
    }

    # Создаём мини contours.geojson + result.json для проверки section_thumbnail_svg
    run_dir = tmp_path / "run1"
    run_dir.mkdir()
    (run_dir / "result.json").write_text(json.dumps({"candidates": ["L4_M"]}), encoding="utf-8")
    (run_dir / "contours.geojson").write_text(
        json.dumps({
            "type": "FeatureCollection",
            "features": [
                {"type": "Feature", "properties": {"kind": "gray"}, "geometry": {"type": "Polygon", "coordinates": [[[10, 10], [90, 10], [90, 70], [10, 70], [10, 10]]]}},
                {"type": "Feature", "properties": {"kind": "region", "name": "IX", "candidate": "L4_M"}, "geometry": {"type": "Polygon", "coordinates": [[[20, 40], [45, 40], [45, 65], [20, 65], [20, 40]]]}},
            ],
        }),
        encoding="utf-8",
    )
    thumb = project_report.section_thumbnail_svg(run_dir, "L4")
    assert thumb.startswith("<svg ") and "#00864b" in thumb and "#c0392b" in thumb

    # 1. XLSX
    book = project_report.build_xlsx(
        project, accepted, series_rows=series_rows, distance_mm={"s1": 0.0, "s2": 3.5},
        pools_rows=pools_rows, questions_doc=questions_doc, section_names={"u-s1": "L4_срез1"},
        excluded=[{"name": "Плохой срез", "stain": "myelin", "job": "jobx", "reason": "устарел"}],
        version="0.0.5",
    )
    sheets = _parse_xlsx(book)
    assert set(sheets) == {
        "Сводка", "Пластины (A2-A3)", "Крупные области (A1)",
        "Серия", "Мышечные пулы", "Вопросы эксперта", "Исключённые",
    }
    assert len(sheets["Сводка"]) == 3  # заголовок + 2 среза
    assert len(sheets["Пластины (A2-A3)"]) == 5  # заголовок + 4 строки
    assert len(sheets["Мышечные пулы"]) == 2
    assert len(sheets["Вопросы эксперта"]) == 3

    # 2. HTML
    html = project_report.build_html(
        project, accepted, series_rows=series_rows, distance_mm={"s1": 0.0, "s2": 3.5},
        thumbnails={"s1": thumb}, pools_rows=pools_rows, questions_doc=questions_doc,
        section_names={"u-s1": "L4_срез1"}, excluded=[{"name": "Плохой срез", "reason": "устарел"}],
        total_sections=3, version="0.0.5",
    )
    assert html.startswith("<!doctype html>")
    assert "Кошка 14 (контроль)" in html
    assert "Заметка &lt;проверка&gt;" in html  # HTML экранирование
    assert "<svg " in html and "chart-svg" in html
    assert "Камбаловидная" in html
    assert "Возраст подтверждён?" in html
    assert "Плохой срез" in html
    assert "@media print" in html
