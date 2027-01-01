"""Браузерные E2E-тесты новых возможностей 0.0.4:
- импорт архива в режиме независимой копии (mode="copy");
- каскадное удаление проекта с восстановлением из корзины;
- пирамидальные WSI-тайлы (>4096 px) в Canvas;
- одновременное наложение нескольких источников и таблица MotorPoolTable с CSV;
- проверка компоновки экранов Gray, Borders, Points и Review на 1280×800 и 1920×1080.
"""
import json
import re
from pathlib import Path

import cv2
import httpx
import pytest

from spinalatlas.core import io, synthetic
from tests.system.test_motor_pools_004 import _synth_pool_source
from tests.system.test_sources import made
from tests.system.test_worker import wait
from tests.web.test_ui import browser, cat_project, local, page  # noqa: F401

# ruff: noqa: F811

pytest.importorskip("playwright")
from playwright.sync_api import expect  # noqa: E402

pytestmark = pytest.mark.browser


def _upload_section(url: str, path: Path, *, name: str, stain: str, project: str, um_per_px: float | None = 4.0) -> dict:
    meta = {"name": name, "stain": stain, "project": project}
    if um_per_px is not None:
        meta["um_per_px"] = um_per_px
    r = httpx.post(
        f"{url}/api/v1/sections",
        files={"file": (path.name, path.read_bytes())},
        data={"meta": json.dumps(meta, ensure_ascii=False)},
        timeout=30,
    )
    r.raise_for_status()
    return r.json()


def _wait_job(url: str, job_id: str, timeout: float = 90) -> dict:
    return wait(lambda: (q := httpx.get(f"{url}/api/v1/jobs/{job_id}", timeout=10).json())["state"] == "done" and q, timeout)


def test_archive_import_mode_copy(local, page, tmp_path):
    """Повторный импорт архива в режиме независимой копии создаёт отдельный проект со срезами и расчётами."""
    _, url = local
    pid = httpx.post(
        f"{url}/api/v1/projects",
        json={"name": "Проект оригинал", "species": "кошка", "age_group": "adult", "stain": "myelin"},
    ).json()["id"]
    img_path = tmp_path / "l4.png"
    io.imwrite(img_path, synthetic.section("L4_M", "myelin", 11)[0])
    s = _upload_section(url, img_path, name="Срез 1", stain="myelin", project=pid)
    j = httpx.post(f"{url}/api/v1/sections/{s['id']}/process", json={"pipeline": "myelin", "params": {"candidates": 1}}).json()[0]
    _wait_job(url, j["id"])

    zip_path = tmp_path / "orig.zip"
    r = httpx.get(f"{url}/api/v1/archive", params={"project": pid, "runs": "last"}, timeout=60)
    r.raise_for_status()
    zip_path.write_bytes(r.content)

    page.goto(f"{url}/projects")
    page.get_by_role("button", name="Загрузить архив").click()
    d = page.get_by_role("dialog")
    d.get_by_label("Файл архива").set_input_files(zip_path)
    expect(d.get_by_text("Предварительная проверка")).to_be_visible()

    # Проект уже есть в коллекции: должен появиться выбор режима «обновить» / «как новый»
    d.get_by_role("radio", name=re.compile("Загрузить как новый отдельный проект")).check()
    expect(d.get_by_text("Предварительная проверка")).to_be_visible()
    d.get_by_label("Название нового проекта").fill("Копия 0.0.4")
    load_btn = d.get_by_role("button", name="Загрузить", exact=True)
    expect(load_btn).to_be_enabled()
    load_btn.click()

    expect(d.get_by_role("heading", name="Архив загружен")).to_be_visible(timeout=30_000)
    expect(d.get_by_text("Новых срезов: 1")).to_be_visible()
    expect(d.get_by_text("Расчётов: 1")).to_be_visible()
    d.get_by_role("link", name="Копия 0.0.4").click()
    expect(page.get_by_role("heading", name="Копия 0.0.4")).to_be_visible()
    expect(page.locator(".tile", has_text="Срез 1")).to_have_count(1)

    projects = httpx.get(f"{url}/api/v1/projects").json()
    assert len(projects) == 2
    by_name = {p["name"]: p for p in projects}
    assert set(by_name) == {"Проект оригинал", "Копия 0.0.4"}
    assert by_name["Проект оригинал"]["id"] != by_name["Копия 0.0.4"]["id"]
    assert by_name["Копия 0.0.4"]["counts"]["sections"] == 1
    assert by_name["Копия 0.0.4"]["counts"]["computed"] == 1


def test_cascade_project_delete_and_restore_from_trash(local, page, tmp_path):
    """Удаление проекта со срезами уносит весь проект в корзину, откуда он целиком восстанавливается."""
    _, url = local
    pid = httpx.post(
        f"{url}/api/v1/projects",
        json={"name": "На удаление", "species": "кошка", "age_group": "adult", "stain": "myelin"},
    ).json()["id"]
    for i, pos in enumerate(("L4_M", "L5_M"), 1):
        p = tmp_path / f"s{i}.png"
        io.imwrite(p, synthetic.section(pos, "myelin", 20 + i)[0])
        _upload_section(url, p, name=f"Срез {i}", stain="myelin", project=pid)

    page.goto(f"{url}/projects/{pid}")
    expect(page.locator(".tile")).to_have_count(2)
    page.get_by_role("button", name="Удалить проект").click()
    confirm = page.get_by_role("dialog")
    expect(confirm).to_contain_text("На удаление")
    expect(confirm).to_contain_text("(2)")
    confirm.get_by_role("button", name="Удалить", exact=True).click()

    expect(page.get_by_role("heading", name="Проекты")).to_be_visible()
    expect(page.get_by_text("На удаление")).to_have_count(0)

    page.get_by_text("Управление", exact=True).click()
    page.get_by_role("link", name="Корзина").click()
    row = page.get_by_role("row", name=re.compile("На удаление"))
    expect(row).to_contain_text("проект")
    expect(row).to_contain_text("срезов: 2")
    row.get_by_role("button", name="Вернуть").click()

    expect(page.get_by_role("heading", name="На удаление")).to_be_visible()
    expect(page.locator(".tile")).to_have_count(2)
    expect(page.locator(".tile", has_text="Срез 1")).to_have_count(1)
    expect(page.locator(".tile", has_text="Срез 2")).to_have_count(1)


def test_wsi_tiles_load_and_render_in_canvas(local, page, tmp_path):
    """Снимок больше 4096 px запрашивает /tiles/info и подгружает тайлы в Canvas при просмотре и зуме."""
    _, url = local
    base_img = synthetic.section("L4_M", "myelin", 33)[0]
    big = cv2.resize(base_img, (4400, 3200), interpolation=cv2.INTER_LINEAR)
    big_path = tmp_path / "wsi_big.jpg"
    cv2.imwrite(str(big_path), cv2.cvtColor(big, cv2.COLOR_RGB2BGR), [int(cv2.IMWRITE_JPEG_QUALITY), 85])
    s = _upload_section(url, big_path, name="Большой WSI", stain="myelin", project=cat_project(url))

    info_responses: list[dict] = []
    tile_responses: list[tuple[int, str]] = []

    def on_response(resp):
        if f"/sections/{s['id']}/tiles/info" in resp.url:
            if resp.status == 200:
                info_responses.append(resp.json())
        elif f"/sections/{s['id']}/tiles/" in resp.url and ".jpg" in resp.url:
            tile_responses.append((resp.status, resp.headers.get("content-type", "")))

    page.on("response", on_response)
    page.goto(f"{url}/sections/{s['id']}")
    expect(page.locator(".canvas svg")).to_be_visible()

    # В sync Playwright нельзя блокировать цикл time.sleep(): ждём через page.wait_for_timeout
    for _ in range(150):
        if len(info_responses) >= 1 and len(tile_responses) >= 1 and page.locator(".canvas svg image").count() >= 2:
            break
        page.wait_for_timeout(100)
    assert len(info_responses) >= 1 and len(tile_responses) >= 1, (info_responses, tile_responses)
    assert info_responses[0]["tiled"] is True
    assert info_responses[0]["width"] == 4400 and info_responses[0]["height"] == 3200
    assert all(st == 200 and "image/jpeg" in ct for st, ct in tile_responses)

    # В SVG помимо обзорного <image> должны появиться тайловые <image>
    assert page.locator(".canvas svg image").count() >= 2
    before_tiles = len(tile_responses)
    for _ in range(3):
        page.get_by_role("button", name="Крупнее").click()
    for _ in range(100):
        if len(tile_responses) > before_tiles:
            break
        page.wait_for_timeout(100)
    assert len(tile_responses) > before_tiles
    assert all(st == 200 for st, _ in tile_responses)


def test_multi_source_overlay_and_motor_pool_table(local, page, tmp_path):
    """Одновременное наложение ChAT + мышечных пулов + второго атласа и таблица MotorPoolTable с фильтром и CSV."""
    _, url = local
    pid = httpx.post(
        f"{url}/api/v1/projects",
        json={"name": "Пулы E2E", "animal": "P1", "species": "кошка", "age_group": "adult", "stain": "neun", "um_per_px": 4.0},
    ).json()["id"]
    img, truth = synthetic.section("L5_M", "neun", seed=7, um_per_px=4.0)
    img_path = tmp_path / "l5_neun.png"
    io.imwrite(img_path, img)
    s = _upload_section(url, img_path, name="NeuN L5", stain="neun", project=pid, um_per_px=4.0)

    pts = [{"x": float(q["x"]), "y": float(q["y"]), "sure": True} for q in truth["neurons"]]
    httpx.put(f"{url}/api/v1/sections/{s['id']}/points", json={"points": pts, "base": 0}, timeout=20).raise_for_status()

    # Загружаем два разных пользовательских источника для L5_M (пулы с ядром/зоной и второй атлас)
    httpx.post(
        f"{url}/api/v1/sources",
        files={"file": ("test-pools.json", _synth_pool_source("L5_M"), "application/json")},
        timeout=20,
    ).raise_for_status()
    httpx.post(
        f"{url}/api/v1/sources",
        files={"file": ("made.json", json.dumps(made("L5_M"), ensure_ascii=False).encode(), "application/json")},
        timeout=20,
    ).raise_for_status()

    j = httpx.post(
        f"{url}/api/v1/sections/{s['id']}/process",
        json={"pipeline": "neurons-from-points", "params": {"position": "L5_M", "candidates": 1}},
        timeout=20,
    ).json()[0]
    _wait_job(url, j["id"])

    page.goto(f"{url}/jobs/{j['id']}")
    expect(page.locator(".verdict")).to_be_visible(timeout=30_000)

    # Все три источника доступны одновременно в группе чекбоксов
    src_group = page.get_by_role("group", name="Активные источники наложения")
    expect(src_group).to_be_visible()
    expect(src_group.get_by_label("Тестовые пулы мышц")).to_be_checked()
    expect(src_group.get_by_label("Придуманные пулы")).to_be_checked()

    # Включаем все три типа слоёв одновременно
    page.locator(".known > label.check").get_by_label("Где лежат мотонейроны").check()
    page.get_by_label("Мотонейронные пулы").check()
    page.get_by_label("Второй атлас: Придуманные пулы").check()
    expect(page.locator(".canvas .motor-zone").first).to_be_visible()
    expect(page.locator(".canvas .pool").first).to_be_visible()
    expect(page.locator(".canvas .border-second").first).to_be_visible()

    # Отключение источника «Придуманные пулы» убирает только его слой второго атласа, остальные остаются
    src_group.get_by_label("Придуманные пулы").uncheck()
    expect(page.locator(".canvas .border-second")).to_have_count(0)
    expect(page.locator(".canvas .motor-zone").first).to_be_visible()
    expect(page.locator(".canvas .pool").first).to_be_visible()
    src_group.get_by_label("Придуманные пулы").check()
    expect(page.locator(".canvas .border-second").first).to_be_visible()

    # Проверяем таблицу MotorPoolTable, фильтр по группе и скачивание CSV
    pool_card = page.get_by_role("region", name="Нейроны по мышечным пулам")
    expect(pool_card).to_be_visible()
    expect(pool_card).to_contain_text("Тестовые пулы мышц")
    expect(pool_card).to_contain_text("Камбаловидная")
    expect(pool_card).to_contain_text("Передняя большеберцовая")
    expect(pool_card).to_contain_text("Мотонейронная зона (ChAT):")

    pool_card.get_by_label("Фильтр по группе мышц").select_option("II")
    expect(pool_card).to_contain_text("Передняя большеберцовая")
    expect(pool_card).not_to_contain_text("Камбаловидная")
    pool_card.get_by_label("Фильтр по группе мышц").select_option("")

    with page.expect_download() as dl:
        pool_card.get_by_role("link", name="Скачать CSV по пулам").click()
    csv_text = Path(dl.value.path()).read_text(encoding="utf-8-sig")
    assert "soleus" in csv_text and "Камбаловидная" in csv_text


@pytest.mark.parametrize("vw,vh", [(1280, 800), (1920, 1080)])
def test_responsive_viewport_layout_004(local, browser, tmp_path, vw, vh):
    """Проверка компоновки экранов Gray, Borders, Points и Review без переполнения на 1280×800 и 1920×1080."""
    _, url = local
    pid = httpx.post(
        f"{url}/api/v1/projects",
        json={"name": f"Компоновка {vw}x{vh}", "species": "кошка", "age_group": "adult", "stain": "myelin"},
    ).json()["id"]
    img_path = tmp_path / f"l4_{vw}.png"
    io.imwrite(img_path, synthetic.section("L4_M", "myelin", 44)[0])
    s = _upload_section(url, img_path, name="Срез макета", stain="myelin", project=pid)
    j = httpx.post(f"{url}/api/v1/sections/{s['id']}/process", json={"pipeline": "myelin", "params": {"candidates": 1}}).json()[0]
    _wait_job(url, j["id"])

    ctx = browser.new_context(viewport={"width": vw, "height": vh}, locale="ru-RU", color_scheme="light")
    pg = ctx.new_page()
    errors: list[str] = []
    pg.on("pageerror", lambda e: errors.append(str(e)))
    pg.on("console", lambda m: errors.append(m.text) if m.type == "error" and "Failed to load resource" not in m.text else None)
    pg.set_default_timeout(20_000)

    try:
        # 1–3. Редакторы с .page-fit: помещаются в окно целиком, холст и правая панель рядом без горизонтального скролла
        for route, ready_sel in (
            (f"/sections/{s['id']}/gray", ".border-gray.border-closed"),
            (f"/jobs/{j['id']}/borders", ".border-lines"),
            (f"/sections/{s['id']}/points", ".canvas svg image"),
        ):
            pg.goto(f"{url}{route}")
            expect(pg.locator(ready_sel).first).to_be_visible(timeout=60_000)
            metrics = pg.evaluate("""() => {
                const doc = document.documentElement;
                const canvas = document.querySelector('.canvas svg')?.getBoundingClientRect();
                const tools = document.querySelector('.tools')?.getBoundingClientRect();
                return {
                    scrollW: doc.scrollWidth, innerW: window.innerWidth,
                    scrollH: doc.scrollHeight, innerH: window.innerHeight,
                    canvas, tools,
                };
            }""")
            assert metrics["scrollW"] <= metrics["innerW"] + 2, (route, metrics)
            assert metrics["scrollH"] <= metrics["innerH"] + 2, (route, metrics)
            c, tl = metrics["canvas"], metrics["tools"]
            assert c is not None and tl is not None, (route, metrics)
            assert c["width"] >= vw * 0.45 and c["height"] >= vh * 0.65, (route, c)
            assert c["y"] + c["height"] <= vh + 2, (route, c)
            assert tl["width"] >= 220 and tl["x"] >= c["x"] + c["width"] - 4, (route, c, tl)

        # 4. Экран Review: нет горизонтального переполнения, карта и форма вердикта видны, холст достаточного размера
        pg.goto(f"{url}/projects/{pid}/review")
        expect(pg.locator(".canvas svg")).to_be_visible(timeout=30_000)
        rev = pg.evaluate("""() => {
            const doc = document.documentElement;
            const canvas = document.querySelector('.canvas svg')?.getBoundingClientRect();
            return { scrollW: doc.scrollWidth, innerW: window.innerWidth, canvas };
        }""")
        assert rev["scrollW"] <= rev["innerW"] + 2, rev
        assert rev["canvas"] is not None
        assert rev["canvas"]["width"] >= vw * 0.40 and rev["canvas"]["height"] >= 300, rev
    finally:
        ctx.close()
    assert not errors, errors
