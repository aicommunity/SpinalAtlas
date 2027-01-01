"""Браузерные E2E-тесты новых возможностей 0.0.5:
- карточка GM-only v4 («Вероятностная оценка v4 (по серому веществу)») на срезе NeuN;
- автономный HTML-отчёт, многолистовой XLSX и пакетная выгрузка figures.zip со страницы «Итоги»;
- автокалибровка порогов NeuN по контрольным участкам на странице /sections/{id}/control.
"""
import io as stdio
import json
import re
import zipfile
from pathlib import Path

import cv2
import httpx
import numpy as np
import pytest

from spinalatlas.core import io, synthetic
from tests.core.test_project_report_005 import _parse_xlsx
from tests.system.test_calibrate_005 import _seed_cells_job
from tests.web.test_ui import browser, local, page  # noqa: F401
from tests.web.test_ui_004 import _upload_section, _wait_job

# ruff: noqa: F811

pytest.importorskip("playwright")
from playwright.sync_api import expect  # noqa: E402

pytestmark = pytest.mark.browser


def test_neun_v4_gm_card_and_project_reports_html_xlsx_figures_zip(local, page, tmp_path):
    """NeuN получает карточку v4_gm, а со страницы «Итоги» скачиваются валидные XLSX, HTML и figures.zip."""
    _, url = local
    pid = httpx.post(
        f"{url}/api/v1/projects",
        json={"name": "Отчёты 0.0.5", "animal": "K5", "species": "кошка", "age_group": "adult", "age_days": 365},
    ).json()["id"]

    # Загружаем миелин L4 и NeuN L5 (с точками нейронов)
    p1 = tmp_path / "l4.png"
    io.imwrite(p1, synthetic.section("L4_M", "myelin", seed=31, um_per_px=4.0)[0])
    s1 = _upload_section(url, p1, name="Срез L4", stain="myelin", project=pid, um_per_px=4.0)

    img2, truth2 = synthetic.section("L5_M", "neun", seed=32, um_per_px=4.0)
    p2 = tmp_path / "l5.png"
    io.imwrite(p2, img2)
    s2 = _upload_section(url, p2, name="Срез L5 NeuN", stain="neun", project=pid, um_per_px=4.0)
    pts2 = [{"x": float(q["x"]), "y": float(q["y"]), "sure": True} for q in truth2["neurons"]]
    httpx.put(f"{url}/api/v1/sections/{s2['id']}/points", json={"points": pts2, "base": 0}, timeout=20).raise_for_status()

    j1 = _wait_job(url, httpx.post(f"{url}/api/v1/sections/{s1['id']}/process", json={"pipeline": "myelin", "params": {"position": "L4_M", "candidates": 1}}).json()[0]["id"])
    j2 = _wait_job(url, httpx.post(f"{url}/api/v1/sections/{s2['id']}/process", json={"pipeline": "neurons-from-points", "params": {"position": "L5_M", "candidates": 1}}).json()[0]["id"])

    # 1. На странице результата NeuN видна карточка GM-only v4
    page.goto(f"{url}/jobs/{j2['id']}")
    est = page.get_by_label("Дополнительная оценка")
    expect(est).to_be_visible()
    expect(est).to_contain_text("Вероятностная оценка v4 (по серому веществу)")
    expect(est).to_contain_text("90 % интервал")

    # Принимаем обе карты и открываем страницу «Итоги»
    httpx.put(f"{url}/api/v1/sections/{s1['id']}/conclusion", json={"job": j1["id"], "level": "L4", "note": "ок", "base": 0}, timeout=20).raise_for_status()
    httpx.put(f"{url}/api/v1/sections/{s2['id']}/conclusion", json={"job": j2["id"], "level": "L5", "note": "ок", "base": 0}, timeout=20).raise_for_status()

    page.goto(f"{url}/projects/{pid}/summary")
    expect(page.get_by_role("link", name="Таблица XLSX")).to_be_visible()
    expect(page.get_by_role("link", name="Отчёт HTML")).to_be_visible()
    expect(page.get_by_role("button", name="Рисунки (ZIP)")).to_be_visible()

    # 2. Скачиваем XLSX по кнопке
    with page.expect_download() as dl_xlsx:
        page.get_by_role("link", name="Таблица XLSX").click()
    xlsx_bytes = Path(dl_xlsx.value.path()).read_bytes()
    sheets = _parse_xlsx(xlsx_bytes)
    assert {"Сводка", "Пластины (A2-A3)", "Крупные области (A1)"}.issubset(sheets.keys())
    assert len(sheets["Сводка"]) == 3

    # 3. Проверяем автономный HTML-отчёт по ссылке кнопки
    html_href = page.get_by_role("link", name="Отчёт HTML").get_attribute("href")
    assert html_href and "/summary.html" in html_href
    r_html = httpx.get(f"{url}{html_href}", timeout=30)
    assert r_html.status_code == 200
    assert "Отчёты 0.0.5" in r_html.text and "<svg " in r_html.text and "chart-svg" in r_html.text

    # 4. Открываем диалог пакетной выгрузки рисунков и скачиваем ZIP
    page.get_by_role("button", name="Рисунки (ZIP)").click()
    dlg = page.get_by_role("dialog")
    expect(dlg.get_by_text("Пакетная выгрузка рисунков")).to_be_visible()
    dlg.get_by_label("Ширина").select_option("120")
    dlg.get_by_label("Язык подписей").select_option("en")
    with page.expect_download() as dl_zip:
        dlg.get_by_role("button", name=re.compile(r"Скачать ZIP \(2 SVG\)")).click()
    zip_bytes = Path(dl_zip.value.path()).read_bytes()
    with zipfile.ZipFile(stdio.BytesIO(zip_bytes)) as z:
        svgs = [n for n in z.namelist() if n.endswith(".svg")]
        assert len(svgs) == 2
        man = json.loads(z.read("manifest.json").decode("utf-8"))
        assert man["options"]["width_mm"] == 120 and man["options"]["lang"] == "en"


def test_control_calibration_ui_flow(local, page, tmp_path):
    """Кнопка автокалибровки на /sections/{id}/control подбирает пороги и ставит пересчёт в очередь."""
    ws_path, url = local
    pid = httpx.post(
        f"{url}/api/v1/projects",
        json={"name": "Калибровка 0.0.5", "animal": "N5", "species": "кошка", "age_group": "adult"},
    ).json()["id"]

    h, w = 240, 260
    img = np.full((h, w, 3), 220, np.uint8)
    lab = np.zeros((h, w), np.int32)
    true_pts = [(50, 60), (120, 60), (190, 60)]
    for idx, (cx, cy) in enumerate(true_pts, start=1):
        cv2.circle(lab, (cx, cy), 10, idx, -1)
        cv2.circle(img, (cx, cy), 10, (50, 50, 50), -1)
    for idx, (cx, cy) in enumerate([(60, 150), (130, 150)], start=4):
        cv2.circle(lab, (cx, cy), 10, idx, -1)
        cv2.circle(img, (cx, cy), 10, (210, 210, 210), -1)
    cv2.circle(lab, (200, 150), 4, 6, -1)
    cv2.circle(img, (200, 150), 4, (50, 50, 50), -1)

    img_path = tmp_path / "calib_ui.png"
    io.imwrite(img_path, img)
    s = _upload_section(url, img_path, name="NeuN Калибровка", stain="neun", project=pid, um_per_px=2.0)

    httpx.put(
        f"{url}/api/v1/sections/{s['id']}/control",
        json={
            "areas": [{"name": "У1", "x": 10, "y": 10, "width": 230, "height": 200}],
            "points": [{"x": x, "y": y, "sure": True} for x, y in true_pts],
            "base": 0,
        },
        timeout=20,
    ).raise_for_status()
    _seed_cells_job(ws_path, s, lab, with_dark=True, dark_mean=[165, 165, 165, 8, 8, 165], dark_scale=165.0)

    page.goto(f"{url}/sections/{s['id']}/control")
    cal_btn = page.get_by_role("button", name="Подобрать пороги по контрольным участкам")
    expect(cal_btn).to_be_visible()
    cal_btn.click()

    box = page.get_by_test_id("calibration-result")
    expect(box).to_be_visible()
    expect(box).to_contain_text("1,000")

    before_jobs = len(httpx.get(f"{url}/api/v1/jobs", params={"section": s["id"]}, timeout=10).json())
    box.get_by_role("button", name="Пересчитать с подобранными порогами").click()
    expect(page.get_by_text("Пересчёт нейронов с подобранными порогами поставлен в очередь")).to_be_visible()

    jobs = httpx.get(f"{url}/api/v1/jobs", params={"section": s["id"]}, timeout=10).json()
    assert len(jobs) > before_jobs
    newest_cells = next(j for j in jobs if j["type"] == "cells.segment" and j["state"] != "done")
    assert newest_cells["params"]["min_dark"] >= 0.05
    assert newest_cells["params"]["min_area"] >= 60
