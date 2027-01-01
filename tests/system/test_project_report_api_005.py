"""Системные тесты Step 3 (0.0.5): /summary.xlsx, /summary.html и пакетная выгрузка /figures.zip."""
from __future__ import annotations

import io as stdio
import json
import zipfile

from spinalatlas.core import io, synthetic
from tests.core.test_project_report_005 import _parse_xlsx
from tests.system.test_frozen import A, finished, live, ws  # noqa: F811, F401
from tests.system.test_server import upload

# ruff: noqa: F811


def test_project_reports_xlsx_html_and_batch_figures_zip(live, ws, tmp_path):
    c = live
    p = c.post(
        f"{A}/projects",
        json={"name": "Отчёт 0.0.5", "animal": "R5", "species": "кошка", "age_group": "adult", "age_days": 400, "group": "опыт"},
    ).json()

    # Без принятых карт figures.zip возвращает 409
    assert c.get(f"{A}/projects/{p['id']}/figures.zip").status_code == 409

    # Загружаем два среза (миелин L4 + NeuN L5), считаем и принимаем оба
    img1, _ = synthetic.section("L4_M", "myelin", seed=3, um_per_px=4.0)
    p1 = tmp_path / "l4.png"
    io.imwrite(p1, img1)
    s1 = upload(c, p1, stain="myelin", project=p["id"], um_per_px=4.0).json()

    img2, truth2 = synthetic.section("L5_M", "neun", seed=4, um_per_px=4.0)
    p2 = tmp_path / "l5.png"
    io.imwrite(p2, img2)
    s2 = upload(c, p2, stain="neun", project=p["id"], um_per_px=4.0).json()
    pts2 = [{"x": float(q["x"]), "y": float(q["y"]), "sure": True} for q in truth2["neurons"]]
    assert c.put(f"{A}/sections/{s2['id']}/points", json={"points": pts2, "base": 0}).status_code == 200

    j1 = finished(c, c.post(f"{A}/sections/{s1['id']}/process", json={"pipeline": "myelin", "params": {"position": "L4_M", "candidates": 1}}).json()[0]["id"])
    j2 = finished(c, c.post(f"{A}/sections/{s2['id']}/process", json={"pipeline": "neurons-from-points", "params": {"position": "L5_M", "candidates": 1}}).json()[0]["id"])
    assert j1["state"] == "done" and j2["state"] == "done"

    assert c.put(f"{A}/sections/{s1['id']}/conclusion", json={"job": j1["id"], "level": "L4", "note": "Чистый миелин", "base": 0}).status_code == 200
    assert c.put(f"{A}/sections/{s2['id']}/conclusion", json={"job": j2["id"], "level": "L5", "note": "NeuN проверен", "base": 0}).status_code == 200

    # Задаём порядок серии и один вопрос эксперта
    assert c.put(f"{A}/projects/{p['id']}/series", json={"order": [s1["id"], s2["id"]], "distance_mm": {s1["id"]: 0.0, s2["id"]: 4.2}, "base": 0}).status_code == 200
    assert c.put(
        f"{A}/projects/{p['id']}/questions",
        json={
            "title": "Проверка",
            "general": [{"id": "g1", "prompt": "Подтвердить группу", "kind": "text", "answer": "опыт"}],
            "sections": [],
            "base": 0,
        },
    ).status_code == 200

    # 1. GET /summary.xlsx
    r_xlsx = c.get(f"{A}/projects/{p['id']}/summary.xlsx")
    assert r_xlsx.status_code == 200, r_xlsx.text
    assert "spreadsheetml.sheet" in r_xlsx.headers["content-type"]
    sheets = _parse_xlsx(r_xlsx.content)
    assert {"Сводка", "Пластины (A2-A3)", "Крупные области (A1)", "Серия", "Вопросы эксперта"}.issubset(sheets.keys())
    assert len(sheets["Сводка"]) == 3
    assert len(sheets["Серия"]) == 3
    assert len(sheets["Вопросы эксперта"]) == 2

    # 2. GET /summary.html (просмотр + ?download=1)
    r_html = c.get(f"{A}/projects/{p['id']}/summary.html")
    assert r_html.status_code == 200, r_html.text
    assert "text/html" in r_html.headers["content-type"]
    assert "sandbox" in r_html.headers.get("content-security-policy", "")
    body = r_html.text
    assert "Отчёт 0.0.5" in body and "P400" in body
    assert "<svg " in body and "chart-svg" in body
    assert "Подтвердить группу" in body

    r_dl = c.get(f"{A}/projects/{p['id']}/summary.html", params={"download": "true"})
    assert r_dl.status_code == 200
    assert "attachment" in r_dl.headers.get("content-disposition", "")

    # 3. GET /figures.zip
    r_zip = c.get(f"{A}/projects/{p['id']}/figures.zip", params={"width_mm": 120, "lang": "en", "crop": "gray", "photo": "false"})
    assert r_zip.status_code == 200, r_zip.text
    assert "application/zip" in r_zip.headers["content-type"]
    with zipfile.ZipFile(stdio.BytesIO(r_zip.content)) as z:
        names = z.namelist()
        svgs = [n for n in names if n.endswith(".svg")]
        assert len(svgs) == 2
        assert "manifest.json" in names and "README.txt" in names
        man = json.loads(z.read("manifest.json").decode("utf-8"))
        assert man["options"]["width_mm"] == 120 and man["options"]["lang"] == "en" and man["options"]["photo"] is False
        assert len(man["figures"]) == 2
        for fn in svgs:
            svg_txt = z.read(fn).decode("utf-8")
            assert svg_txt.startswith("<svg ") and 'width="120mm"' in svg_txt
            assert "Level " in svg_txt  # английские подписи
