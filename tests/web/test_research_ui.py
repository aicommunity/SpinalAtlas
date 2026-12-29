"""Проверка результатов одного среза и измеренной неполной серии в рабочем браузере."""

import json

import httpx
import pytest

from spinalatlas.core import io, synthetic
from tests.system.test_worker import wait
from tests.web.test_ui import browser, local, page, shot  # noqa: F401

pytest.importorskip("playwright")
from playwright.sync_api import expect  # noqa: E402

pytestmark = pytest.mark.browser


def _upload(api, tmp_path, project, index, pos, seed):
    image = tmp_path / f"{index}.png"
    io.imwrite(image, synthetic.section(pos, "myelin", seed)[0])
    meta = {"project": project, "name": f"Срез {index}", "stain": "myelin", "um_per_px": 4}
    upload = api.post("/sections", data={"meta": json.dumps(meta)}, files={"file": (image.name, image.read_bytes(), "image/png")})
    return upload.raise_for_status().json()["id"]


def _project(api, tmp_path, *, calculate):
    p = api.post("/projects", json={"name": "Измеренная серия", "animal": "1", "species": "кошка", "age_group": "adult"}).raise_for_status().json()["id"]
    ids, jobs = [], []
    for i, pos in enumerate(("T8_R", "T12_R", "L2_R"), start=1):
        sid = _upload(api, tmp_path, p, i, pos, 64 + i)
        ids.append(sid)
        if calculate:
            response = api.post(f"/sections/{sid}/process", json={"pipeline": "myelin", "params": {"candidates": 2}})
            jobs.append(response.raise_for_status().json()[0]["id"])
    api.put(f"/projects/{p}/series", json={"order": ids, "base": 0}).raise_for_status()
    return p, ids, jobs


def test_synthetic_t1_profile_and_report(local, page, tmp_path):  # noqa: F811
    _, url = local
    with httpx.Client(base_url=f"{url}/api/v1", timeout=30) as api:
        project = {"name": "Проверка профиля", "animal": "1", "species": "кошка", "age_group": "adult"}
        pid = api.post("/projects", json=project).raise_for_status().json()["id"]
        sid = _upload(api, tmp_path, pid, 1, "T1_C", 31415)
        task = api.post(f"/sections/{sid}/process", json={"pipeline": "myelin", "params": {}}).raise_for_status().json()[0]
        job = task["id"]
        state = wait(lambda: (r := api.get(f"/jobs/{job}").json())["state"] in ("done", "failed") and r, 100)
        assert state["state"] == "done", state["error"]
        level = api.get(f"/jobs/{job}/map").raise_for_status().json()["level"]
        research = level["research"]
        assert research == state["result"]["research"]
        assert research["version"] == 3 and level["best_segment"] == research["segment"] == "T1"
        assert research["profile_check"] == {"before": "L4", "shape": "T1", "after": "T1", "review": True}
        assert research["baseline"] == "T1"
        peaks = "Пик до поправки L4, по нормированной форме T1, пик после поправки T1."
        mass = f"До поправки на L4 и его соседей приходилось {int(research['mass_within_1_baseline'] * 100 + 0.5)} % веса."
        page.set_viewport_size({"width": 1536, "height": 730})
        page.goto(f"{url}/jobs/{job}")
        estimate = page.get_by_role("region", name="Дополнительная оценка")
        expect(estimate.locator("b")).to_have_text(research["segment"])
        expect(page.locator(".verdict")).to_contain_text("T1")
        expect(page.locator(".result .region-name").first).to_be_visible()
        expect(estimate.locator(".estimate-profile")).to_be_hidden()
        canvas = page.locator(".canvas svg").bounding_box()
        assert canvas["y"] + canvas["height"] <= 731
        shot(page, "research-profile-compact")
        estimate.get_by_text("Как читать результат").click()
        line = estimate.locator(".estimate-profile")
        expect(line).to_be_visible()
        expect(line).to_contain_text(peaks)
        expect(line).to_contain_text(mass)
        expect(line).to_contain_text("Сверьте контуры и отдел")
        page.set_viewport_size({"width": 1440, "height": 1120})
        shot(page, "research-profile")
        page.get_by_role("tab", name="Отчёт").click()
        report = page.frame_locator("iframe")
        expect(report.get_by_text(peaks, exact=False)).to_be_visible()
        expect(report.get_by_text(mass, exact=False)).to_be_visible()
        page.goto(f"{url}/api/v1/jobs/{job}/files/report.html")
        expect(page.get_by_text(peaks, exact=False)).to_be_visible()
        shot(page, "research-profile-report")


def test_distance_dialog_keeps_gaps_and_checks_order(local, page, tmp_path):  # noqa: F811
    _, url = local
    with httpx.Client(base_url=f"{url}/api/v1", timeout=30) as api:
        p, ids, _ = _project(api, tmp_path, calculate=False)
        path = f"/projects/{p}/series"
        page.goto(url + path)
        edit = page.get_by_role("button", name="Координаты срезов")
        edit.click()
        dialog = page.get_by_role("dialog")
        save = dialog.get_by_role("button", name="Сохранить")
        dialog.get_by_text("Заполнить с постоянным шагом").click()
        dialog.get_by_label("Шаг, мм").fill("3,125")
        dialog.get_by_role("button", name="Заполнить от нуля").click()
        expect(dialog.get_by_label("Срез 3, Срез 3, мм")).to_have_value("6,25")
        second = dialog.get_by_label("Срез 2, Срез 2, мм")
        second.fill("6,25")
        expect(save).to_be_disabled()
        expect(dialog.get_by_text("Положение должно быть больше предыдущего измерения.")).to_be_visible()
        second.fill("")
        expect(save).to_be_enabled()
        shot(page, "research-distances")
        page.set_viewport_size({"width": 390, "height": 844})
        assert dialog.evaluate("node => node.scrollWidth <= node.clientWidth")
        shot(page, "research-distances-mobile")
        page.set_viewport_size({"width": 1440, "height": 900})
        save.click()
        expect(dialog).not_to_be_visible()
        expect(page.get_by_text("Измерено 2 из 3")).to_be_visible()
        expect(page.get_by_text("Не указано расстояние.")).to_be_visible()
        current = api.get(path).raise_for_status().json()
        assert current["distance_mm"] == {ids[0]: 0, ids[2]: 6.25}
        page.get_by_role("button", name="Ниже: Срез 1", exact=True).click()
        expect(page.locator("tbody tr").first).to_contain_text("Срез 2")
        assert api.get(path).raise_for_status().json()["distance_mm"] == current["distance_mm"]
        edit.click()
        dialog.get_by_role("button", name="Очистить поля").click()
        save.click()
        expect(dialog).not_to_be_visible()
        expect(page.get_by_text("Измерено 0 из 3")).to_be_visible()
        assert api.get(path).raise_for_status().json()["distance_mm"] == {}


def test_section_and_measured_series_are_additional(local, page, tmp_path):  # noqa: F811
    _, url = local
    with httpx.Client(base_url=f"{url}/api/v1", timeout=30) as api:
        p, ids, jobs = _project(api, tmp_path, calculate=True)
        for job in jobs:
            state = wait(lambda j=job: (r := api.get(f"/jobs/{j}").json())["state"] in ("done", "failed") and r, 100)
            assert state["state"] == "done", state["error"]
            assert state["params"]["research_version"] == 3
        level = api.get(f"/jobs/{jobs[0]}/map").raise_for_status().json()["level"]
        research = level["research"]
        assert research["status"] in ("review", "research_only")
        assert research["version"] == 3
        probe = research["ventral"]
        narrow, wide = probe["probes"]
        check = f"До проверки {probe['before']}, сужение {narrow}, расширение {wide}."
        lumbar = api.get(f"/jobs/{jobs[2]}/map").raise_for_status().json()["level"]["research"]
        assert "ventral" not in lumbar
        page.set_viewport_size({"width": 1536, "height": 730})
        page.goto(f"{url}/jobs/{jobs[0]}")
        estimate = page.get_by_role("region", name="Дополнительная оценка")
        expect(estimate.locator("b")).to_have_text(research["segment"])
        expect(page.locator(".verdict")).to_contain_text(level["best_segment"])
        expect(estimate.locator(".estimate-ventral")).to_be_hidden()
        expect(page.locator(".result .region-name").first).to_be_visible()
        canvas = page.locator(".canvas svg").bounding_box()
        assert canvas["y"] + canvas["height"] <= 731
        shot(page, "research-compact-map")
        estimate.get_by_text("Как читать результат").click()
        expect(estimate.locator(".estimate-ventral")).to_contain_text(check)
        expect(estimate.locator(".estimate-ventral")).to_be_visible()
        expect(estimate.get_by_text("Точность на новом животном", exact=False)).to_be_visible()
        expect(estimate.get_by_role("meter")).to_have_count(5)
        expect(page.locator(".result .region-name").first).to_be_visible()
        page.set_viewport_size({"width": 1440, "height": 1120})
        shot(page, "research-map")
        page.get_by_role("tab", name="Отчёт").click()
        report = page.frame_locator("iframe")
        expect(report.get_by_text(check, exact=False)).to_be_visible()
        expect(report.get_by_text("при неизменном весовом профиле", exact=False)).to_be_visible()
        shot(page, "research-report")
        page.set_viewport_size({"width": 1536, "height": 730})
        page.goto(f"{url}/sections/{ids[0]}")
        expect(estimate.locator("b")).to_have_text(research["segment"])
        expect(page.locator(".canvas .border").first).to_be_visible()
        shot(page, "research-compact-section")
        estimate.get_by_text("Как читать результат").click()
        expect(estimate.locator(".estimate-ventral")).to_contain_text(check)
        page.set_viewport_size({"width": 1440, "height": 1120})
        shot(page, "research-section")
        path = f"/projects/{p}/series"
        initial = api.get(path).raise_for_status().json()
        positions = dict(zip(ids, [0, 25.5, 43]))
        api.put(path, json={"order": ids, "base": initial["revision"], "distance_mm": positions}).raise_for_status()
        rows = api.get(path).raise_for_status().json()["rows"]
        assert [r["joint"] for r in rows] == [r["joint"] for r in initial["rows"]]
        assert all(r["accepted"] is None for r in rows)
        page.goto(url + path)
        result = page.locator(".series-estimate")
        expect(result).to_have_count(3)
        overlay = page.get_by_label("Добавить на график")
        marks = page.locator(".estimate-diamond")
        expect(marks).to_have_count(0)
        for method in ("primary", "sparse", "multi"):
            overlay.select_option(method)
            expect(marks).to_have_count(3)
        for i, row in enumerate(rows):
            values = " · ".join(row["research"][k] for k in ("primary", "sparse", "multi"))
            expect(result.nth(i).locator("summary")).to_contain_text(values)
        result.first.locator("summary").click()
        expect(result.first.get_by_text("С двумя профилями", exact=False)).to_be_visible()
        expect(result.first.get_by_role("button")).to_have_count(0)
        page.set_viewport_size({"width": 1440, "height": 1480})
        shot(page, "research-series")
        page.set_viewport_size({"width": 390, "height": 844})
        assert page.locator(".series").evaluate("node => node.scrollWidth <= node.clientWidth")
        page.locator(".chart").evaluate("node => node.scrollIntoView()")
        shot(page, "research-series-mobile")
