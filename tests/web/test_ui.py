"""Сценарии в настоящем браузере: python -m playwright install chromium"""
import json
import os
import re
import subprocess
import sys
import time
import zipfile
from pathlib import Path

import httpx
import numpy as np
import psutil
import pytest

from spinalatlas.core import io, synthetic
from spinalatlas.core.paths import ENV, init_workspace
from spinalatlas.core.segments import SEGMENTS
from spinalatlas.server.accounts import Accounts
from tests.system.test_worker import free_port, wait

pytest.importorskip("playwright")
from playwright.sync_api import expect, sync_playwright  # noqa: E402

pytestmark = pytest.mark.browser
SHOTS = os.environ.get("SPINALATLAS_SHOTS")


def start(ws, *extra, env=None):
    env = {"SPINALATLAS_LEARN": str(ws.parent / "learn"), **(env or {})}
    port, orch = free_port(), free_port()
    (ws / "server.yaml").write_text(f"port: {port}\norchestrator_port: {orch}\ncpu_slots: 2\nnets: false\n" + "".join(extra), encoding="utf-8")
    p = subprocess.Popen([sys.executable, "-m", "spinalatlas", "up"], env={**os.environ, ENV: str(ws), "PYTHONIOENCODING": "utf-8", **(env or {})},
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    url = f"http://127.0.0.1:{port}"

    def ready():
        assert p.poll() is None
        try:
            return httpx.get(f"{url}/api/v1/health", timeout=2).status_code == 200
        except httpx.TransportError:
            return False
    try:
        wait(ready, 60)
    except BaseException:  # не поднялась — не оставлять её части работать
        tree = psutil.Process(p.pid).children(recursive=True) if p.poll() is None else []
        p.kill()
        psutil.wait_procs(tree, timeout=20)
        raise
    return p, url


@pytest.fixture(scope="module")
def browser():
    with sync_playwright() as p:
        b = p.chromium.launch()
        yield b
        b.close()


@pytest.fixture
def local(tmp_path):
    ws = init_workspace(tmp_path / "ws")
    p, url = start(ws)
    yield ws, url
    p.kill()
    p.wait()


@pytest.fixture
def page(browser):
    c = browser.new_context(viewport={"width": 1440, "height": 900}, locale="ru-RU", color_scheme="light")
    pg = c.new_page()
    errors = []
    pg.on("pageerror", lambda e: errors.append(str(e)))
    pg.on("console", lambda m: errors.append(m.text) if m.type == "error" and "Failed to load resource" not in m.text else None)
    pg.set_default_timeout(15000)
    yield pg
    c.close()
    assert not errors, errors


def cat_project(url):
    return httpx.post(f"{url}/api/v1/projects", json={"name": "Кошка", "species": "кошка"}).json()["id"]


def shot(page, name):
    if SHOTS:
        page.screenshot(path=f"{SHOTS}/{name}.png")


def test_project_from_empty_to_report(local, page, tmp_path):
    """Первый путь исследователя: проект животного, снимок, расчёт, отчёт."""
    ws, url = local
    io.imwrite(tmp_path / "срез.png", synthetic.section("L4_M", "myelin", 3)[0])
    page.goto(url)
    expect(page.get_by_text("Проектов пока нет")).to_be_visible()
    page.get_by_role("button", name="Новый проект").click()
    page.get_by_label("Название").fill("Кошка 12")
    page.get_by_label("Группа").fill("контроль")
    expect(page.get_by_label("Вид животного")).to_have_value("кошка")
    page.get_by_role("group", name="Для новых срезов").get_by_label("Окраска").select_option("myelin")
    page.get_by_role("group", name="Для новых срезов").get_by_label("Масштаб").fill("4,0")
    page.get_by_role("button", name="Создать проект").click()  # возраст не выбран: проект не создаётся
    expect(page.get_by_role("dialog")).to_be_visible()
    page.get_by_label("Возраст животного").select_option("adult")
    shot(page, "project_new")
    page.get_by_role("button", name="Создать проект").click()
    expect(page.get_by_role("heading", name="Кошка 12")).to_be_visible()
    expect(page.get_by_text("Загрузите снимки поперечных срезов этого животного")).to_be_visible()
    page.get_by_role("button", name="Загрузить снимки").click()
    page.get_by_label("Файлы снимков").set_input_files(tmp_path / "срез.png")
    expect(page.get_by_label("Название")).to_have_value("срез")
    page.get_by_label("Название").fill("Учебный L4")
    expect(page.get_by_label("Окраска")).to_have_value("myelin")  # взято из проекта
    shot(page, "upload")
    page.get_by_role("dialog").get_by_role("button", name="Загрузить снимки").click()
    expect(page.get_by_role("heading", name="Учебный L4")).to_be_visible()
    expect(page.get_by_role("navigation", name="Где я").get_by_role("link", name="Кошка 12")).to_be_visible()
    assert page.title() == "Учебный L4 — SpinalAtlas"
    page.get_by_role("button", name="Рассчитать").click()
    d = page.get_by_role("dialog")
    expect(d.get_by_role("radio", name=re.compile("Карта пластин"))).to_be_checked()  # окраска подсказывает расчёт
    d.get_by_text("Параметры").click()
    d.get_by_label("Сколько вариантов уровня").fill("99")
    expect(d.get_by_role("button", name="Рассчитать")).to_be_disabled()
    d.get_by_label("Сколько вариантов уровня").fill("2")
    shot(page, "process")
    d.get_by_role("button", name="Рассчитать").click()
    page.get_by_role("link", name="Учебный L4: карта пластин").click()
    expect(page.get_by_text("готово", exact=True)).to_be_visible(timeout=60000)
    expect(page.locator(".result .region-name").first).to_be_visible()
    shot(page, "result")
    page.get_by_role("tab", name="Отчёт").click()
    report = page.frame_locator("iframe")
    expect(report.get_by_role("heading", name=re.compile("сегмент среза"))).to_be_visible()
    expect(report.get_by_text("Площадь, мм²")).to_be_visible()  # масштаб известен
    shot(page, "report")
    page.get_by_role("tab", name="Файлы и входы").click()
    expect(page.get_by_text("Что вошло в расчёт")).to_be_visible()
    with page.expect_download() as f:
        page.get_by_role("link", name="Скачать всё").click()
    assert f.value.suggested_filename.endswith(".zip")
    page.get_by_role("navigation", name="Где я").get_by_role("link", name="Учебный L4").click()
    expect(page.get_by_text("сегмент L4").first).to_be_visible()
    shot(page, "section")
    page.get_by_role("link", name="Обзор").click()
    expect(page.get_by_text("Осталось проверить их и принять: 1")).to_be_visible()
    shot(page, "project")
    assert httpx.get(f"{url}/api/v1/projects").json()[0]["counts"]["computed"] == 1


def test_many_pictures_at_once(local, page, tmp_path):
    """Пачка: общие сведения, повтор назван по имени, рассчитать всё одной кнопкой, найти нужное."""
    _, url = local
    files = []
    for n, pos in enumerate(("C6_M", "T8_R", "L6_M")):
        files.append(tmp_path / f"срез {n + 1}.png")
        io.imwrite(files[-1], synthetic.section(pos, "myelin", 20 + n)[0])
    pid = httpx.post(f"{url}/api/v1/projects", json={"name": "Кошка 13", "species": "кошка", "stain": "myelin"}).json()["id"]
    page.goto(f"{url}/projects/{pid}/sections")
    page.get_by_role("button", name="Загрузить снимки").click()
    page.get_by_label("Файлы снимков").set_input_files(files)
    expect(page.get_by_text("выбрано: 3")).to_be_visible()
    expect(page.get_by_role("dialog").get_by_label("Название")).to_have_count(0)
    page.get_by_role("dialog").get_by_role("button", name="Загрузить снимки").click()
    expect(page.locator(".tile")).to_have_count(3)
    page.get_by_role("button", name="Загрузить снимки").click()
    page.get_by_label("Файлы снимков").set_input_files(files[:2])
    page.get_by_role("dialog").get_by_role("button", name="Загрузить снимки").click()
    expect(page.get_by_text("уже загружен: «срез 1»")).to_be_visible()
    page.keyboard.press("Escape")
    page.get_by_role("link", name="Обзор").click()
    page.get_by_role("button", name="Рассчитать").click()
    expect(page.get_by_text("Идут расчёты")).to_be_visible()
    expect(page.locator(".path li").nth(1)).to_contain_text("3 из 3", timeout=90000)
    page.get_by_role("complementary").get_by_role("link", name="Срезы", exact=True).click()
    page.get_by_label("Найти срез").fill("срез 2")
    expect(page.locator(".tile")).to_have_count(1)
    shot(page, "sections")


def test_mode_a_fixes_a_wrong_map(local, page, tmp_path):
    """Срез загружен вверх ногами: программа предупредила, человек поправил поворот, канал и сегмент, карта пересчитана."""
    _, url = local
    img = synthetic.section("L4_M", "myelin", 31)[0]
    io.imwrite(tmp_path / "a.png", img[::-1, ::-1].copy())
    s = httpx.post(f"{url}/api/v1/sections", files={"file": ("a.png", (tmp_path / "a.png").read_bytes())}, data={"meta": json.dumps({"name": "Перевёрнутый", "stain": "myelin", "um_per_px": 4, "project": cat_project(url)})}).json()
    j = httpx.post(f"{url}/api/v1/sections/{s['id']}/process", json={"pipeline": "myelin", "params": {"candidates": 2}}).json()[0]
    page.goto(f"{url}/jobs/{j['id']}")
    warning = page.locator(".warning", has_text="Проверьте поворот снимка")
    expect(warning).to_contain_text("на 180°", timeout=60000)
    shot(page, "result_wrong")
    warning.get_by_role("button", name="Исправить").click()
    page.get_by_role("radio", name=re.compile("180°, похоже на верный")).click()
    page.get_by_role("checkbox", name="Сегмент известен из протокола").check()
    page.get_by_role("combobox", name="от", exact=True).select_option("L3")
    page.get_by_role("combobox", name="до", exact=True).select_option("L5")
    shot(page, "fix")
    page.get_by_role("button", name="Пересчитать").click()
    expect(page.locator(".verdict")).to_contain_text("сегмент L4", timeout=60000)
    expect(page.get_by_text("Выбор сегмента ограничен человеком: L3–L5")).to_be_visible()
    expect(page.locator(".warning")).to_have_count(0)
    # контур: начать с найденного программой, поправить канал, вернуться и пересчитать
    page.get_by_role("button", name="Исправить", exact=True).click()
    page.get_by_role("link", name="Открыть и поправить").click()
    expect(page.locator(".border-gray.border-found")).to_have_count(1)
    page.get_by_role("button", name="Канал", exact=True).click()
    page.locator(".canvas svg").focus()
    for _ in range(3):
        page.keyboard.press("ArrowRight")
    expect(page.locator(".canal:not(.canal-found)")).to_have_count(1)
    shot(page, "contour")
    page.get_by_role("button", name="Сохранить").click()
    expect(page.get_by_role("status").filter(has_text="Сохранено")).to_be_visible()
    page.get_by_role("link", name="Назад к карте").click()
    expect(page.get_by_text("Вы их исправили, расчёт возьмёт вашу правку.")).to_be_visible()
    page.get_by_role("dialog").get_by_role("button", name="Отмена").click()
    expect(page.locator(".warning", has_text="Карта устарела")).to_contain_text("контуры среза")
    before = page.url
    page.get_by_role("button", name="Повторить").click()  # точный повтор берёт прежние входы
    expect(page.get_by_text("Результат совпал с исходным полностью")).to_be_visible(timeout=60000)
    page.goto(before)
    page.locator(".warning").get_by_role("button", name="Исправить").click()
    page.get_by_role("button", name="Пересчитать").click()
    page.wait_for_url(lambda u: before.split("?")[0] not in u)
    expect(page.locator(".verdict")).to_contain_text("сегмент L4", timeout=60000)
    new = httpx.get(f"{url}/api/v1/jobs/{page.url.split('/')[-1]}").json()
    assert new["params"]["gray"] and new["params"]["level_from"] == "L3"
    # сведения о месте и линейка
    b = page.locator(".canvas svg").bounding_box()
    page.mouse.click(b["x"] + b["width"] / 2 - 60, b["y"] + b["height"] / 2 + 40)
    expect(page.locator(".about-spot")).to_contain_text(re.compile("Что говорят варианты|нет серого"))
    page.get_by_role("button", name="Линейка").click()
    # При открытии линейки браузер может прокрутить панель и изменить положение холста.
    canvas = page.locator(".canvas svg")
    canvas.click(position={"x": 200, "y": 200})
    canvas.click(position={"x": 300, "y": 200})
    expect(page.locator(".about-spot")).to_contain_text(re.compile(r"Длина .* мкм"))
    page.goto(f"{url}/sections/{s['id']}/gray")
    page.get_by_text("История", exact=True).click()
    expect(page.get_by_text("Версия 1")).to_be_visible()


def test_mode_b_moves_a_border(local, page, tmp_path):
    """Границу двигают мышью на снимке: таблица меняется, в результате видно, что провёл человек, правку можно найти в истории."""
    _, url = local
    io.imwrite(tmp_path / "b.png", synthetic.section("L5_M", "myelin", 41)[0])
    s = httpx.post(f"{url}/api/v1/sections", files={"file": ("b.png", (tmp_path / "b.png").read_bytes())}, data={"meta": json.dumps({"name": "Для границ", "stain": "myelin", "um_per_px": 4, "project": cat_project(url)})}).json()
    j = httpx.post(f"{url}/api/v1/sections/{s['id']}/process", json={"pipeline": "myelin", "params": {"candidates": 2}}).json()[0]
    page.goto(f"{url}/jobs/{j['id']}")
    page.get_by_role("button", name="Исправить", exact=True).click(timeout=60000)
    page.get_by_role("radio", name=re.compile("Двигать границы на срезе")).check()
    shot(page, "fix_mode")
    page.get_by_role("button", name="Перейти к границам").click()
    expect(page.get_by_text("Замечаний нет")).to_be_visible()
    expect(page.get_by_role("button", name="Пересчитать")).to_be_disabled()  # ничего не изменено
    # самая широкая граница: точка на её середине в координатах экрана
    at = page.evaluate("""() => {
        const all = [...document.querySelectorAll('.border-lines')].map((e) => [e, e.getBoundingClientRect()]);
        const e = all.sort((a, b) => b[1].width / (1 + b[1].height) - a[1].width / (1 + a[1].height))[0][0];
        const p = e.getPointAtLength(e.getTotalLength() / 2).matrixTransform(e.getScreenCTM());
        return [p.x, p.y];
    }""")
    page.mouse.click(*at)
    expect(page.locator(".border-lines.picked")).to_have_count(1)
    page.mouse.click(*at)  # ещё один щелчок вставляет точку, если её здесь не было
    v = page.evaluate("""([x, y]) => { const q = [...document.querySelectorAll('.vertex')].map((e) => { const b = e.getBoundingClientRect(); return [b.x + b.width / 2, b.y + b.height / 2]; });
        return q.sort((a, b) => Math.hypot(a[0] - x, a[1] - y) - Math.hypot(b[0] - x, b[1] - y))[0]; }""", at)
    page.mouse.move(*v)
    page.mouse.down()
    page.mouse.move(v[0], v[1] + 5, steps=3)
    page.mouse.move(v[0], v[1] + 9, steps=3)
    page.mouse.up()
    expect(page.locator(".border-lines.border-own")).to_have_count(1)
    expect(page.get_by_text(re.compile("Проведено человеком: [1-9]"))).to_be_visible()
    page.get_by_label("Почему сдвинуто").fill("край виден на снимке")
    shot(page, "borders")
    page.get_by_role("button", name="Пересчитать").click()
    note = page.locator(".note", has_text="Границы правил человек")
    expect(note).to_contain_text("край виден на снимке", timeout=60000)
    expect(page.get_by_role("cell", name="правил человек").first).to_be_visible()
    expect(page.locator(".result .border-own")).to_have_count(1)
    shot(page, "result_manual")
    page.get_by_role("button", name="Повторить").click()
    expect(page.get_by_text("Результат совпал с исходным полностью")).to_be_visible(timeout=60000)
    page.goto(f"{url}/sections/{s['id']}")
    expect(page.get_by_role("link", name="Для границ: карта с правкой границ").first).to_be_visible()


def test_accept_compare_and_draw(local, page, tmp_path):
    """Принять карту, сравнить с другим расчётом, сохранить рисунок для статьи."""
    _, url = local
    io.imwrite(tmp_path / "c.png", synthetic.section("L4_M", "myelin", 51)[0])
    pid = httpx.post(f"{url}/api/v1/projects", json={"name": "Кошка 21", "species": "кошка", "stain": "myelin"}).json()["id"]
    s = httpx.post(f"{url}/api/v1/sections", files={"file": ("c.png", (tmp_path / "c.png").read_bytes())}, data={"meta": json.dumps({"name": "Принятый", "stain": "myelin", "um_per_px": 4, "project": pid})}).json()
    go = lambda **p: httpx.post(f"{url}/api/v1/sections/{s['id']}/process", json={"pipeline": "myelin", "params": {"candidates": 1, **p}}).json()[0]["id"]
    a, b = go(), go(level_from="L6", level_to="L7")
    page.goto(f"{url}/jobs/{a}")
    page.get_by_role("button", name="Принять карту").click(timeout=60000)
    expect(page.get_by_label("Окончательный сегмент")).to_have_value("L4")
    page.get_by_label("Окончательный сегмент").select_option("L5")
    expect(page.get_by_role("button", name="Пересчитать для L5")).to_be_visible()
    expect(page.get_by_role("button", name=re.compile("Принять карту"))).to_have_count(0)
    page.get_by_label("Окончательный сегмент").select_option("L4")
    page.get_by_label("Замечание").fill("проверено по протоколу")
    page.get_by_role("button", name="Принять карту").click()
    expect(page.locator(".conclusion")).to_contain_text("сегмент L4 — проверено по протоколу")
    shot(page, "accepted")
    # рисунок: предпросмотр и оба файла
    page.get_by_role("button", name="Рисунок для статьи").click()
    d = page.get_by_role("dialog")
    expect(d.get_by_role("img", name="Предпросмотр рисунка")).to_be_visible()
    page.wait_for_function("() => { const i = document.querySelector('.figure-preview'); return i.complete && i.naturalWidth > 0; }")
    d.get_by_label("Ширина").select_option("85")
    shot(page, "figure")
    with page.expect_download() as f:
        d.get_by_role("button", name="Сохранить PNG").click()
    png = Path(f.value.path()).read_bytes()
    assert f.value.suggested_filename == "Принятый.png" and png[1:4] == b"PNG"
    width, at = int.from_bytes(png[16:20], "big"), png.index(b"pHYs")
    assert abs(width - 85 / 25.4 * 300) < 2 and int.from_bytes(png[at + 4:at + 8], "big") == 11811  # 300 точек на дюйм
    with page.expect_download() as f:
        d.get_by_role("button", name="Сохранить SVG").click()
    svg = Path(f.value.path()).read_text(encoding="utf-8")
    words = " ".join(re.sub("<[^>]+>", " ", svg).split())
    assert [w for w in ("Сегмент L4", "Veshchitskii", "край серого вещества") if w not in words] == [] and re.search(r"\b\d+ (мкм|мм)\b", words)
    if SHOTS:
        Path(SHOTS, "figure_file.png").write_bytes(png)
    page.keyboard.press("Escape")
    # сравнение
    wait(lambda: httpx.get(f"{url}/api/v1/jobs/{b}").json()["state"] == "done", 60)
    page.reload()
    page.get_by_label("Сравнить с…").select_option(b)
    expect(page.get_by_role("heading", name="Сравнение расчётов")).to_be_visible()
    expect(page.get_by_text("Сегмент от: L6 → —")).to_be_visible()
    expect(page.locator("tr.changed").first).to_be_visible()
    shot(page, "compare")
    page.goto(f"{url}/projects/{pid}")
    expect(page.locator(".path li").nth(2)).to_contain_text("1 из 1")
    expect(page.get_by_text("Все карты построены и приняты")).to_be_visible()


def test_areas_and_cells_from_a_table(local, page, tmp_path):
    """Участок для оценки выделяют мышью; клетки берут из таблицы QuPath в микрометрах."""
    _, url = local
    img, truth = synthetic.section("L5_M", "neun", 52)
    io.imwrite(tmp_path / "n.png", img)
    s = httpx.post(f"{url}/api/v1/sections", files={"file": ("n.png", (tmp_path / "n.png").read_bytes())}, data={"meta": json.dumps({"name": "Для таблицы", "stain": "neun", "um_per_px": 2, "project": cat_project(url)})}).json()
    page.goto(f"{url}/sections/{s['id']}")
    page.get_by_role("link", name="Проверка поиска нейронов").click()
    b = page.locator(".canvas svg").bounding_box()
    x, y = b["x"] + b["width"] / 2, b["y"] + b["height"] / 2
    page.mouse.move(x - 120, y - 80)
    page.mouse.down()
    page.mouse.move(x + 60, y + 90, steps=5)
    page.mouse.up()
    expect(page.locator(".area text")).to_have_text("У1")
    page.mouse.click(x, y)
    expect(page.get_by_text("уверенных 1, спорных 0")).to_be_visible()
    page.get_by_role("button", name="Сохранить").click()
    expect(page.get_by_text("ещё нет законченного поиска нейронов")).to_be_visible()
    d = httpx.get(f"{url}/api/v1/sections/{s['id']}/control").json()
    assert len(d["areas"]) == 1 and d["areas"][0]["width"] > 20 and len(d["points"]) == 1
    page.get_by_role("link", name="Назад", exact=True).click()
    page.get_by_role("link", name="Нейроны", exact=True).click()
    rows = [f"срез\tНейрон\t{q['x'] * 2:.1f}\t{q['y'] * 2:.1f}" for q in truth["neurons"]] + ["срез\tНейрон\t99999\t5"]
    page.locator("input[type=file]").set_input_files({"name": "cells.txt", "mimeType": "text/plain", "buffer": ("Image\tClass\tCentroid X µm\tCentroid Y µm\n" + "\n".join(rows)).encode()})
    expect(page.get_by_text(f"Строк в таблице: {len(rows)}, на снимок попало точек: {len(rows) - 1}")).to_be_visible()
    shot(page, "import")
    page.get_by_role("button", name="Взять эти точки").click()
    page.get_by_role("button", name="Сохранить").click()
    expect(page.get_by_role("status").filter(has_text="Сохранено")).to_be_visible()
    p = httpx.get(f"{url}/api/v1/sections/{s['id']}/points").json()["points"]
    assert len(p) == len(truth["neurons"]) and abs(p[0]["x"] - truth["neurons"][0]["x"]) < 0.2


def test_series_of_ten_to_the_summary(local, page, tmp_path):
    """Десять срезов одного мозга: загрузка пачкой, расчёт, порядок, принятие, сводка, сравнение с другим животным."""
    _, url = local
    api = httpx.Client(base_url=f"{url}/api/v1", timeout=30)
    pid = api.post("/projects", json={"name": "Кошка 31", "species": "кошка", "animal": "31", "group": "контроль", "stain": "myelin", "um_per_px": 4}).json()["id"]
    levels = ("C5_M", "C6_M", "C8_M", "T3_R", "T8_R", "T12_R", "L2_R", "L4_M", "L5_M", "L6_M")
    files = []
    for n, pos in enumerate(levels, 1):
        files.append(tmp_path / f"срез {n}.png")
        io.imwrite(files[-1], synthetic.section(pos, "myelin", 60 + n)[0])
    page.goto(f"{url}/projects/{pid}/sections")
    page.get_by_role("button", name="Загрузить снимки").click()
    page.get_by_label("Файлы снимков").set_input_files(files)
    expect(page.locator(".previews img")).to_have_count(6)  # видно, как лежат срезы, ещё до загрузки
    page.get_by_role("dialog").get_by_role("button", name="Загрузить снимки").click()
    expect(page.locator(".tile")).to_have_count(10, timeout=30000)
    page.get_by_role("link", name="Обзор").click()
    page.get_by_role("button", name="Рассчитать").click()
    # На CPU десять срезов обсчитываются в два потока. Сохраняем требование готовности всех десяти.
    expect(page.locator(".path li").nth(1)).to_contain_text("10 из 10", timeout=180_000)
    page.get_by_role("link", name="Серия").click()
    page.get_by_role("button", name="Добавить все, по названиям").click()
    rows = page.locator("table tbody tr")
    expect(rows).to_have_count(10)
    expect(rows.nth(9)).to_contain_text("срез 10")  # «срез 10» после «срез 9», а не после «срез 1»
    expect(page.locator(".heat").first).to_be_visible()
    expect(page.get_by_text("В серии меньше")).to_have_count(0)
    shot(page, "series")
    page.get_by_role("button", name="Ниже: срез 1", exact=True).click()
    expect(rows.nth(0)).to_contain_text("срез 2")
    page.get_by_role("button", name="Выше: срез 1", exact=True).click()
    expect(rows.nth(0)).to_contain_text("срез 1")
    r = api.get(f"/projects/{pid}/series").json()["rows"]
    near = [abs(SEGMENTS.index(q["joint"]) - SEGMENTS.index(p.split("_")[0])) <= 1 for q, p in zip(r, levels)]
    assert sum(near) >= 9, [(q["own"], q["joint"], p) for q, p in zip(r, levels)]
    for q in r:
        if q["joint"] != q["own"] or q.get("refused"):
            params = {"level_from": q["joint"], "level_to": q["joint"], "candidates": 1}
            q["job"] = api.post(f"/jobs/{q['job']}/again", json={"params": params}).json()["id"]
            wait(lambda j=q["job"]: api.get(f"/jobs/{j}").json()["state"] == "done", 60)
        api.put(f"/sections/{q['section']}/conclusion", json={"job": q["job"], "level": q["joint"]}).raise_for_status()
    page.get_by_role("link", name="Итоги").click()
    expect(page.locator("table.numbers tbody tr")).to_have_count(10)
    expect(page.locator(".small-plots .chart").first).to_be_visible()
    shot(page, "summary")
    with page.expect_download() as f:
        page.get_by_role("link", name="Скачать таблицу").click()
    text = Path(f.value.path()).read_text(encoding="utf-8-sig")
    assert f.value.suggested_filename == "Кошка 31.csv" and text.count("Кошка 31") > 60
    # второе животное: два среза другой группы
    other = api.post("/projects", json={"name": "Кошка 32", "species": "кошка", "animal": "32", "group": "опыт"}).json()["id"]
    for n, pos in enumerate(("L4_M", "L5_M")):
        io.imwrite(tmp_path / "o.png", synthetic.section(pos, "myelin", 80 + n)[0])
        s = api.post("/sections", files={"file": ("o.png", (tmp_path / "o.png").read_bytes())}, data={"meta": json.dumps({"name": f"о{n}", "stain": "myelin", "um_per_px": 4, "project": other})}).json()
        j = api.post(f"/sections/{s['id']}/process", json={"pipeline": "myelin", "params": {"candidates": 1, "level_from": pos[:2], "level_to": pos[:2]}}).json()[0]["id"]
        wait(lambda j=j: api.get(f"/jobs/{j}").json()["state"] == "done", 60)
        api.put(f"/sections/{s['id']}/conclusion", json={"job": j, "level": pos[:2]}).raise_for_status()
    page.get_by_role("link", name="Сравнение животных").click()
    page.get_by_label("Показатель").select_option("area_mm2")
    expect(page.locator(".small-plots .chart").first).to_be_visible()
    page.get_by_label("Сегменты от").select_option("L1")
    expect(page.get_by_role("row", name=re.compile("Кошка 32"))).to_contain_text("опыт")
    expect(page.get_by_text(re.compile("Меньше трёх срезов: .*Кошка 32"))).to_be_visible()
    shot(page, "animals")


def test_scale_from_the_bar_on_the_picture(local, page, tmp_path):
    _, url = local
    img = np.full((400, 900, 3), 230, np.uint8)
    img[300:310, 100:350] = 0  # линейка 250 пикселей
    io.imwrite(tmp_path / "bar.png", img)
    s = httpx.post(f"{url}/api/v1/sections", files={"file": ("bar.png", (tmp_path / "bar.png").read_bytes())}, data={"meta": '{"name": "С линейкой"}'}).json()
    page.goto(f"{url}/sections/{s['id']}")
    page.get_by_role("link", name="Измерить по линейке").click()
    b = page.locator(".canvas svg image").bounding_box()
    k = b["width"] / 900
    page.mouse.click(b["x"] + 100 * k, b["y"] + 305 * k)
    page.mouse.click(b["x"] + 350 * k, b["y"] + 305 * k)
    page.get_by_label("Длина линейки").fill("500")
    expect(page.get_by_text(re.compile("Масштаб: [12][,.]"))).to_be_visible()
    page.get_by_role("button", name="Сохранить").click()
    expect(page.get_by_role("heading", name="С линейкой")).to_be_visible()
    assert abs(httpx.get(f"{url}/api/v1/sections/{s['id']}").json()["um_per_px"] - 2) < 0.05


def drawn(url, tmp_path, pos="L4_M", name="Срез 7"):
    io.imwrite(tmp_path / "drawn.png", synthetic.section(pos, "myelin", 0)[0])
    return httpx.post(f"{url}/api/v1/sections", files={"file": ("drawn.png", (tmp_path / "drawn.png").read_bytes())}, data={"meta": json.dumps({"name": name, "stain": "myelin", "project": cat_project(url)})}).json()


def test_section_in_its_own_window(local, page, tmp_path):
    """Отдельное окно — та же страница без меню: в нём работают, а первое окно видит сохранённое само."""
    _, url = local
    s = drawn(url, tmp_path, name="В двух окнах")
    page.goto(f"{url}/sections/{s['id']}")
    expect(page.locator(".path-section")).to_contain_text("ещё не найдены")
    with page.expect_popup() as opened:
        page.get_by_role("button", name="В отдельном окне").click()
    own = opened.value
    expect(own.get_by_role("heading", name="В двух окнах")).to_be_visible()
    expect(own.locator(".side, .rail")).to_have_count(0)
    own.get_by_role("link", name="Контуры", exact=True).click()  # и после перехода окно остаётся отдельным
    expect(own.locator(".vertex").first).to_be_visible(timeout=60_000)
    expect(own.locator(".side, .rail")).to_have_count(0)
    expect(own.get_by_role("button", name="В отдельном окне")).to_have_count(0)
    own.locator(".canvas svg").focus()
    own.keyboard.press(".")
    own.keyboard.press("ArrowUp")
    own.get_by_role("button", name="Сохранить").click()
    expect(own.get_by_text("Сохранено")).to_be_visible()
    expect(page.locator(".path-section")).not_to_contain_text("ещё не найдены")  # первое окно обновилось без перезагрузки
    own.close()
    page.get_by_role("link", name="Контуры", exact=True).click()
    expect(page.locator(".vertex").first).to_be_visible()
    page.locator(".canvas svg").focus()
    page.keyboard.press(".")
    page.keyboard.press("ArrowUp")
    page.get_by_role("button", name="В отдельном окне").click()  # несохранённое в новое окно не попало бы: об этом сказано
    expect(page.get_by_role("alert")).to_contain_text("Сначала сохраните")
    page.get_by_role("button", name="Сохранить").click()
    expect(page.get_by_text("Сохранено")).to_be_visible()


def test_picture_takes_most_of_the_page(local, browser, tmp_path):
    """Небольшой экран: снимку достаётся не меньше 45 % окна, рядом с уроком — не меньше трети. Панель и меню прячутся, выбор запоминается."""
    _, url = local
    s = drawn(url, tmp_path, "L6_M")
    c = browser.new_context(viewport={"width": 1536, "height": 730}, locale="ru-RU", color_scheme="light")
    p = c.new_page()
    p.set_default_timeout(15000)

    def share():
        p.locator(".canvas svg").wait_for(timeout=60_000)
        b = p.locator(".canvas svg").bounding_box()
        assert b["y"] + b["height"] <= 731  # помещается без прокрутки
        return b["width"] * b["height"] / (1536 * 730)
    p.goto(f"{url}/sections/{s['id']}")
    before = share()
    assert before > 0.45
    seen = "() => document.querySelector('.canvas svg > g').getScreenCTM().a"
    k = p.evaluate(seen)
    p.get_by_role("button", name="Скрыть панель").click()
    p.get_by_role("button", name="Свернуть меню").click()
    expect(p.locator(".rail")).to_be_visible()
    assert share() > before + 0.15
    p.set_viewport_size({"width": 1536, "height": 900})
    wait(lambda: p.evaluate(seen) > k * 1.1, 10)  # снимок, показанный целиком, вырос вместе с окном
    p.reload()
    expect(p.get_by_role("button", name="Показать панель")).to_be_visible()
    p.get_by_role("button", name="Показать меню").click()
    expect(p.get_by_role("link", name="Проекты", exact=True).first).to_be_visible()
    p.keyboard.press("Escape")
    expect(p.locator(".side")).to_have_count(0)
    p.get_by_role("button", name="Показать меню").click()
    p.get_by_role("button", name="Закрепить меню").click()
    p.get_by_role("button", name="Показать панель").click()
    p.evaluate("() => localStorage.clear()")
    p.set_viewport_size({"width": 1536, "height": 730})
    httpx.post(f"{url}/api/v1/learn/units/m5_map/begin", timeout=60)
    wait(lambda: httpx.get(f"{url}/api/v1/learn/training").json()["state"] == "ready", 90)
    q = next(j for j in httpx.get(f"{url}/training/api/v1/jobs?state=done&limit=50").json() if j["type"].startswith("section."))
    p.goto(f"{url}/training/jobs/{q['id']}")
    expect(p.locator(".dock")).to_be_visible()
    assert share() > 0.33
    shot(p, "research-compact-lesson")
    c.close()


def test_logs_are_selected_and_downloaded(local, page, tmp_path):
    ws, url = local
    page.goto(f"{url}/logs")
    box = page.locator("pre.log")
    expect(box).to_contain_text("Uvicorn running")
    page.get_by_role("button", name="Выделить всё").click()
    assert page.evaluate("() => getSelection().toString()").strip() == box.inner_text().strip()
    page.evaluate("() => getSelection().removeAllRanges()")
    box.focus()
    page.keyboard.press("Control+a")  # только журнал, а не вся страница
    assert page.evaluate("() => getSelection().toString()").strip() == box.inner_text().strip()
    with page.expect_download() as one:
        page.get_by_role("link", name="Скачать журнал").click()
    assert one.value.suggested_filename == "spinalatlas-server.log"
    assert Path(one.value.path()).read_bytes() in (ws / "state/logs/server.log").read_bytes()
    with page.expect_download() as every:
        page.get_by_role("link", name="Скачать все журналы").click()
    with zipfile.ZipFile(every.value.path()) as z:
        assert {"server.log", "supervisor.log", "orchestrator.log", "worker.log"} <= set(z.namelist())
    j = httpx.post(f"{url}/api/v1/jobs", json={"items": [{"type": "system.selftest", "params": {"seconds": 1}}]}).json()[0]
    wait(lambda: httpx.get(f"{url}/api/v1/jobs/{j['id']}").json()["state"] == "done", 60)
    page.goto(f"{url}/jobs/{j['id']}")
    page.get_by_text("Журнал", exact=True).click()
    with page.expect_download() as mine:
        page.get_by_role("link", name="Скачать журнал").click()
    assert mine.value.suggested_filename == f"spinalatlas-job-{j['seq']}.log"
    assert Path(mine.value.path()).read_text(encoding="utf-8").split() == page.locator("pre.log").inner_text().split()


def test_steps_tell_what_is_done_and_by_whom(local, page, tmp_path):
    """Полоса над снимком: на миелине нейронов нет и сказано почему; после расчёта контуры «нашла программа»; последний шаг открывает заключение."""
    _, url = local
    s = drawn(url, tmp_path, "L7_M", "Шаги")
    page.goto(f"{url}/sections/{s['id']}")
    steps = page.locator(".path-section")
    expect(steps.locator("li strong")).to_have_text(["1. Снимок", "2. Контуры", "3. Карта", "4. Заключение", "Нейроны"])
    expect(steps).to_contain_text("нужен срез NeuN")
    expect(steps.locator("[aria-current=step]")).to_contain_text("Контуры")
    httpx.post(f"{url}/api/v1/sections/{s['id']}/process", json={"pipeline": "myelin", "params": {"candidates": 1}})
    expect(steps.locator("li").nth(1)).to_contain_text("нашла программа", timeout=60_000)
    expect(steps.locator("[aria-current=step]")).to_contain_text("карта ещё не принята")
    assert len({round(h) for h in steps.locator("li").evaluate_all("(a) => a.map((q) => q.getBoundingClientRect().height)")}) == 1
    page.get_by_role("link", name="Заключение", exact=True).click()
    expect(page.get_by_role("button", name="Принять карту")).to_be_in_viewport()
    io.imwrite(tmp_path / "n.png", synthetic.section("L5_M", "neun", 4)[0])
    n = httpx.post(f"{url}/api/v1/sections", files={"file": ("n.png", (tmp_path / "n.png").read_bytes())}, data={"meta": '{"name": "Шаги NeuN", "stain": "neun"}'}).json()
    page.goto(f"{url}/sections/{n['id']}")
    expect(steps.locator("li strong")).to_have_text(["1. Снимок", "2. Нейроны", "3. Контуры", "4. Карта", "5. Заключение"])
    page.get_by_role("link", name="Нейроны", exact=True).click()
    expect(page.get_by_role("heading", name="Нейроны", level=1)).to_be_visible()


def test_thoracic_level_comes_with_a_warning(local, page, tmp_path):
    """В грудном отделе уверенный ответ бывает неверным: об этом сказано рядом с сегментом, а в утолщениях строки нет."""
    _, url = local
    project = cat_project(url)
    for pos, count in (("T6_R", 1), ("L5_M", 0)):
        io.imwrite(tmp_path / f"{pos}.png", synthetic.section(pos, "myelin", 0)[0])
        s = httpx.post(f"{url}/api/v1/sections", files={"file": (f"{pos}.png", (tmp_path / f"{pos}.png").read_bytes())}, data={"meta": json.dumps({"stain": "myelin", "project": project})}).json()
        j = httpx.post(f"{url}/api/v1/sections/{s['id']}/process", json={"pipeline": "myelin", "params": {"candidates": 1}}).json()[0]["id"]
        page.goto(f"{url}/jobs/{j}")
        expect(page.get_by_text("вместе с соседними сегментами")).to_be_visible(timeout=60_000)
        expect(page.get_by_text("Срезы от T3 до L1 почти одинаковы")).to_have_count(count)


def test_other_species_comes_with_a_warning(local, page, tmp_path):
    """Атлас сделан по кошке: у проекта с крысой об этом сказано и до расчёта, и при отказе от переноса."""
    _, url = local
    io.imwrite(tmp_path / "r.png", synthetic.section("L4_M", "myelin", 41)[0])
    page.goto(f"{url}/projects")
    page.get_by_role("button", name="Новый проект").click()
    d = page.get_by_role("dialog")
    d.get_by_label("Название").fill("Крыса 7")
    d.get_by_label("Вид животного").fill("крыса")
    d.get_by_label("Возраст животного").select_option("adult")
    d.get_by_role("button", name="Создать проект").click()
    page.wait_for_url(lambda u: "/projects/" in u)
    pid = page.url.split("/projects/")[1].split("/")[0]
    s = httpx.post(f"{url}/api/v1/sections", files={"file": ("r.png", (tmp_path / "r.png").read_bytes())}, data={"meta": json.dumps({"name": "Крысиный", "stain": "myelin", "project": pid})}).json()
    page.goto(f"{url}/sections/{s['id']}")
    page.get_by_role("button", name=re.compile("Рассчитать|Построить")).first.click()
    expect(page.get_by_role("dialog").locator(".warning")).to_contain_text("Животное — крыса, а атлас сделан по виду «кошка»")
    page.get_by_role("dialog").get_by_role("button", name="Отмена").click()
    j = httpx.post(f"{url}/api/v1/sections/{s['id']}/process", json={"pipeline": "myelin", "params": {"candidates": 1}}).json()[0]
    page.goto(f"{url}/jobs/{j['id']}")
    expect(page.locator(".warning", has_text="Животное — крыса")).to_be_visible(timeout=60000)
    expect(page.locator(".verdict")).to_contain_text("Перенос с другого вида отключён")
    expect(page.locator(".conclusion, .result .region-name")).to_have_count(0)


def test_age_or_species_changes_the_map(local, page, tmp_path):
    """Возраст выбирают для одного расчёта или в проекте. Неверный возраст карта замечает, смена возраста в проекте делает её устаревшей."""
    _, url = local
    io.imwrite(tmp_path / "k.png", synthetic.section("L4_M", "myelin", 43)[0])
    pid = httpx.post(f"{url}/api/v1/projects", json={"name": "Возраст 1", "species": "кошка"}).json()["id"]
    s = httpx.post(f"{url}/api/v1/sections", files={"file": ("k.png", (tmp_path / "k.png").read_bytes())}, data={"meta": json.dumps({"name": "Срез с возрастом", "stain": "myelin", "project": pid})}).json()
    page.goto(f"{url}/projects/{pid}")
    expect(page.get_by_text("Укажите возраст животного: от него зависит сегмент.")).to_be_visible()
    page.goto(f"{url}/sections/{s['id']}")
    page.get_by_role("button", name="Рассчитать", exact=True).click()
    page.get_by_role("dialog").get_by_label("Возраст животного").select_option("young")
    shot(page, "process_age")
    page.get_by_role("dialog").get_by_role("button", name="Рассчитать").click()
    page.get_by_role("link", name="Открыть карту", exact=True).last.click(timeout=60_000)
    expect(page.locator(".note", has_text="Учтён возраст: котёнок")).to_be_visible(timeout=60_000)
    warning = page.locator(".warning", has_text="больше подходит взрослому животному")
    expect(warning).to_be_visible()
    shot(page, "result_age")
    warning.get_by_role("button", name="Исправить").click()
    expect(page.get_by_role("dialog").get_by_label("Возраст животного")).to_have_value("")  # выбор для одного расчёта не переносится на следующий
    page.get_by_role("dialog").get_by_role("button", name="Отмена").click()

    page.goto(f"{url}/projects/{pid}")
    page.get_by_text("Укажите возраст животного").locator("..").get_by_role("button", name="Изменить сведения").click()
    page.get_by_role("dialog").get_by_label("Возраст животного").select_option("adult")
    page.get_by_role("dialog").get_by_role("button", name="Сохранить").click()
    expect(page.get_by_text("Укажите возраст животного: от него зависит сегмент.")).to_have_count(0)
    page.get_by_role("link", name=re.compile("Срез с возрастом")).click()
    expect(page.locator(".warning", has_text="изменилось: возраст животного")).to_be_visible()
    page.get_by_role("link", name="Открыть карту", exact=True).first.click()
    page.get_by_role("button", name="Исправить", exact=True).first.click()
    expect(page.get_by_role("dialog").get_by_text("Возраст животного: взрослое. Так указано в проекте.")).to_be_visible()
    old = page.url.split("?")[0]
    page.get_by_role("dialog").get_by_role("button", name="Пересчитать").click()
    page.wait_for_url(lambda u: u.split("?")[0] != old)
    expect(page.locator(".note", has_text="Учтён возраст: взрослое животное")).to_be_visible(timeout=60_000)
    expect(page.locator(".warning")).to_have_count(0)


def test_trash_and_help(local, page, tmp_path):
    """Удалённый срез возвращается из корзины; знак «?» открывает статью о той странице, где он нажат."""
    _, url = local
    io.imwrite(tmp_path / "t.png", synthetic.section("L4_M", "myelin", 71)[0])
    s = httpx.post(f"{url}/api/v1/sections", files={"file": ("t.png", (tmp_path / "t.png").read_bytes())}, data={"meta": '{"name": "Удалённый зря", "stain": "myelin"}'}).json()
    page.goto(f"{url}/sections/{s['id']}")
    page.get_by_role("button", name="Изменить сведения").click()
    page.get_by_role("dialog").get_by_role("button", name="Удалить").click()
    page.get_by_role("dialog").last.get_by_role("button", name="Удалить", exact=True).click()
    page.get_by_text("Управление", exact=True).click()
    page.get_by_role("link", name="Корзина").click()
    page.get_by_role("row", name=re.compile("Удалённый зря")).get_by_role("button", name="Вернуть").click()
    expect(page.get_by_role("heading", name="Удалённый зря")).to_be_visible()
    page.goto(f"{url}/sections/{s['id']}/gray")
    page.get_by_role("link", name="Справка об этой странице").click()
    expect(page.get_by_role("heading", name="Контуры и канал", level=1)).to_be_visible()
    page.get_by_label("Найти в справке").fill("брандмауэр")
    expect(page.locator(".help nav a")).to_have_count(1)


def test_network_page_before_opening(local, page):
    """Сеть не открывается без пароля. Само открытие проверяется в tests/system и в приёмке: здесь адрес не меняется."""
    _, url = local
    page.goto(url)
    page.get_by_text("Управление").click()
    page.get_by_role("link", name="Доступ из сети").click()
    expect(page.locator(".card-on")).to_contain_text("Только этот компьютер")
    page.get_by_role("button", name="Открыть доступ").click()
    page.get_by_label("Имя").fill("хозяин")
    page.get_by_label("Пароль").fill("123")
    page.get_by_role("button", name="Открыть доступ").click()
    assert page.get_by_label("Пароль").evaluate("e => !e.validity.valid")
    shot(page, "access")
    assert not httpx.get(f"{url}/api/v1/health").json()["auth_required"]


def test_job_can_be_stopped_and_repeated(local, page):
    _, url = local
    j = httpx.post(f"{url}/api/v1/jobs", json={"items": [{"type": "system.selftest", "title": "Долгая", "params": {"seconds": 300}}]}).json()[0]
    page.goto(f"{url}/jobs")
    page.get_by_role("link", name="Долгая").click()
    expect(page.locator(".log")).to_contain_text("шаг 1", timeout=20000)
    page.get_by_role("button", name="Остановить").click()
    expect(page.get_by_text("отменено", exact=True)).to_be_visible(timeout=20000)
    page.get_by_role("button", name="Запустить снова").click()
    expect(page.get_by_text("идёт", exact=True)).to_be_visible(timeout=20000)
    httpx.post(f"{url}/api/v1/jobs/{j['id']}/cancel")


def screen(page, pid, url, x, y):
    """Точка страницы атласа -> точка экрана, по настоящему преобразованию слоя."""
    m = page.locator(".canvas svg > g").evaluate("g => { const m = g.getScreenCTM(); return [m.a, m.e, m.f]; }")
    return x * m[0] + m[1], y * m[0] + m[2]


@pytest.fixture
def isolated_atlas(tmp_path):
    """Правки обводок и история проверок принадлежат одному сценарию."""
    ws = init_workspace(tmp_path / "atlas-ws")
    p, url = start(ws)
    try:
        yield ws, url
    finally:
        p.kill()
        p.wait()


def test_atlas_edit_draw_undo_and_review(isolated_atlas, page):
    ws, url = isolated_atlas
    page.goto(f"{url}/atlas")
    expect(page.get_by_text("Проверено 0 из 84")).to_be_visible()
    page.locator('a[href="/atlas/L5_C"]').click()
    expect(page.get_by_text("Замечаний нет")).to_be_visible()
    shot(page, "atlas")
    p = httpx.get(f"{url}/api/v1/atlas/L5_C").json()
    ix = min((r for r in p["regions"] if r["name"] == "IX"), key=lambda r: abs(max(q[1] for q in r["polygon"]) - min(q[1] for q in r["polygon"])))
    label = next(q for q in p["labels"] if q[0] == "VII")
    # выбрать линию щелчком и удалить: области сливаются, проверка это замечает
    line = max((q for q in p["lines"] if q[0] != q[-1]), key=len)
    a = screen(page, "L5_C", url, *line[len(line) // 2])
    page.mouse.click(*a)
    expect(page.locator(".border.picked")).to_have_count(1)
    page.keyboard.press("Delete")
    expect(page.locator(".problems li").first).to_be_visible()
    expect(page.get_by_role("button", name="Проверено, сохранить")).to_be_disabled()
    page.keyboard.press("Control+z")
    expect(page.get_by_text("Замечаний нет")).to_be_visible()
    # новое ядро: замкнутая линия и подпись
    page.get_by_role("button", name="Условная линия").click()
    cx, cy = label[1] + 85, label[2] - 5  # свободное место внутри VII
    for dx, dy in ((-20, -20), (20, -20), (20, 20), (-20, 20), (-20, -20)):
        page.mouse.click(*screen(page, "L5_C", url, cx + dx, cy + dy))
    expect(page.locator(".border-virtual:not(.drafting)")).to_have_count(len(p["virtual"]) + 1)
    page.get_by_role("button", name="Подпись").click()
    page.get_by_label("Имя области").select_option("CN")
    page.mouse.click(*screen(page, "L5_C", url, cx, cy))
    expect(page.get_by_text("Замечаний нет")).to_be_visible()
    page.get_by_role("button", name="Проверено, сохранить").click()
    expect(page.get_by_text("проверено", exact=True)).to_be_visible()
    saved = httpx.get(f"{url}/api/v1/atlas/L5_C").json()
    assert saved["reviewed"] and "CN" in {r["name"] for r in saved["regions"]} and len(saved["regions"]) == len(p["regions"]) + 1 and ix
    page.get_by_role("navigation", name="Где я").get_by_role("link", name="Атлас").click()
    expect(page.get_by_text("Проверено 1 из 84")).to_be_visible()


def test_leaving_with_changes_asks(local, page):
    _, url = local
    page.goto(f"{url}/atlas/L6_R")
    expect(page.get_by_text("Замечаний нет")).to_be_visible()
    page.get_by_role("button", name="Подпись").click()
    page.mouse.click(700, 500)
    expect(page.locator(".problems li").first).to_be_visible()
    asked = []
    page.once("dialog", lambda d: (asked.append(d.message), d.dismiss()))
    page.get_by_role("link", name="Проекты", exact=True).click()
    page.wait_for_timeout(300)
    assert asked and page.url.endswith("/atlas/L6_R")
    page.once("dialog", lambda d: d.accept())
    page.get_by_role("link", name="Проекты", exact=True).click()
    expect(page.get_by_role("heading", name="Проекты")).to_be_visible()


def test_contour_and_points_on_section(local, page, tmp_path):
    ws, url = local
    io.imwrite(tmp_path / "neun.png", synthetic.section("L5_M", "neun", 1)[0])
    s = httpx.post(f"{url}/api/v1/sections", files={"file": ("neun.png", (tmp_path / "neun.png").read_bytes())}, data={"meta": json.dumps({"name": "Клетки", "stain": "neun", "project": cat_project(url)})}).json()
    page.goto(f"{url}/sections/{s['id']}/gray")
    b = page.locator(".canvas svg").bounding_box()
    c = (b["x"] + b["width"] / 2, b["y"] + b["height"] / 2)
    for dx, dy in ((-120, -90), (120, -90), (140, 100)):
        page.mouse.click(c[0] + dx, c[1] + dy)
    expect(page.locator(".warning", has_text="Контур не замкнут")).to_be_visible()
    page.mouse.dblclick(c[0] - 140, c[1] + 100)
    expect(page.locator(".border-gray.border-closed")).to_have_count(1)
    page.get_by_role("button", name="Сохранить").click()
    expect(page.get_by_role("status").filter(has_text="Сохранено")).to_be_visible()
    ring = httpx.get(f"{url}/api/v1/sections/{s['id']}/gray").json()["xy"]
    assert len(ring) == 4
    page.get_by_role("link", name="Назад", exact=True).click()
    page.get_by_role("link", name="Нейроны", exact=True).click()
    expect(page.locator(".canvas svg")).to_be_visible()
    page.mouse.click(c[0], c[1])
    page.get_by_role("button", name="Спорная").click()
    page.mouse.click(c[0] + 60, c[1])
    expect(page.get_by_text("уверенных 1, спорных 1")).to_be_visible()
    page.mouse.click(c[0], c[1])  # точка другого вида становится спорной
    expect(page.get_by_text("уверенных 0, спорных 2")).to_be_visible()
    page.mouse.click(c[0], c[1])  # точка того же вида убирается
    expect(page.get_by_text("уверенных 0, спорных 1")).to_be_visible()
    page.get_by_role("button", name="Сохранить").click()
    expect(page.get_by_role("status").filter(has_text="Сохранено")).to_be_visible()
    assert [p["sure"] for p in httpx.get(f"{url}/api/v1/sections/{s['id']}/points").json()["points"]] == [False]
    # размеченный участок: переход приближает снимок, сохранение точек его не теряет
    area = {"name": "Угол", "x": 10, "y": 10, "width": 80, "height": 60}
    httpx.put(f"{url}/api/v1/sections/{s['id']}/control", json={"points": [], "areas": [area]}).raise_for_status()
    page.goto(f"{url}/sections/{s['id']}/control")
    expect(page.locator(".area rect")).to_have_count(1)
    wide = page.locator(".area rect").bounding_box()["width"]
    page.get_by_label("Размеченный участок").select_option("Угол")
    page.wait_for_function("w => document.querySelector('.area rect').getBoundingClientRect().width > 3 * w", arg=wide)
    b = page.locator(".area rect").bounding_box()
    page.mouse.click(b["x"] + b["width"] / 2, b["y"] + b["height"] / 2)
    page.get_by_role("button", name="Сохранить").click()
    expect(page.get_by_role("status").filter(has_text="Сохранено")).to_be_visible()
    d = httpx.get(f"{url}/api/v1/sections/{s['id']}/control").json()
    assert d["areas"] == [area] and 10 < d["points"][0]["x"] < 90


def test_two_people_with_different_rights(browser, tmp_path):
    ws = init_workspace(tmp_path / "net")
    a = Accounts(ws / "state")
    a.create("Анна", "пароль Анны", "researcher", must_change=False)
    a.create("Борис", "временный", "observer")
    a.create("шеф", "пароль шефа", "admin", must_change=False)
    a.close()
    p, url = start(ws, "auth: true\n")
    try:
        one, two = (browser.new_context(locale="ru-RU").new_page() for _ in range(2))
        for q in (one, two):
            q.set_default_timeout(15000)
            q.goto(url)
        one.get_by_label("Имя").fill("Анна")
        one.get_by_label("Пароль").fill("не тот")
        one.get_by_role("button", name="Войти").click()
        expect(one.get_by_text("неверное имя или пароль")).to_be_visible()
        one.get_by_label("Пароль").fill("пароль Анны")
        one.get_by_role("button", name="Войти").click()
        expect(one.get_by_role("button", name="Новый проект")).to_be_visible()
        two.get_by_label("Имя").fill("Борис")
        two.get_by_label("Пароль").fill("временный")
        two.get_by_role("button", name="Войти").click()
        two.get_by_label("Прежний пароль").fill("временный")
        two.get_by_label("Новый пароль").fill("свой пароль")
        two.get_by_role("button", name="Сменить пароль").click()
        expect(two.get_by_text("Проектов пока нет")).to_be_visible()
        expect(two.get_by_role("button", name="Новый проект")).to_have_count(0)
        two.goto(f"{url}/atlas/L4_M")
        expect(two.get_by_text("нет прав на правку")).to_be_visible()
        httpx.post(f"{url}/api/v1/auth/login", json={"name": "шеф", "password": "пароль шефа"}).raise_for_status()
        one.get_by_role("button", name="Выйти").click()
        expect(one.get_by_role("button", name="Войти")).to_be_visible()
    finally:
        p.kill()
        p.wait()


def test_course_quiz_and_code_lesson(local, page):
    """Ошибка объясняется и исправляется, код запускается и проверяется, успехи видны в программе курса."""
    from spinalatlas.learn import catalog
    from tests.learn.solutions import FILES
    _, url = local
    units = catalog.load()["units"]

    def answer(uid, wrong=0):
        for i, q in enumerate(units[uid]["quiz"]):
            o = next(o for o in q["options"] if bool(o.get("right")) != (i < wrong))
            page.locator("#quiz fieldset").nth(i).get_by_label(o["text"], exact=True).check()
        page.get_by_role("button", name="Ответить").click()

    page.goto(url)
    page.get_by_role("link", name="Курс", exact=True).click()
    expect(page.get_by_role("radio", name=re.compile("Работа в SpinalAtlas"))).to_have_attribute("aria-checked", "true")  # по умолчанию — работа в программе
    shot(page, "learn")
    expect(page.get_by_role("link", name="Начать: Первый результат")).to_be_visible()
    expect(page.get_by_text("не просмотрел гистолог")).to_have_count(0)
    page.get_by_role("radio", name=re.compile("С анатомией среза")).click()
    expect(page.get_by_text("не просмотрел гистолог")).to_be_visible()
    shot(page, "learn")
    page.get_by_role("link", name=re.compile("^Начать:")).click()
    expect(page.locator(".lesson figure img").first).to_be_visible()
    page.wait_for_function("[...document.querySelectorAll('.lesson img')].every(i => { i.loading = 'eager'; return i.complete && i.naturalWidth > 0 })")  # все рисунки нашлись
    page.locator(".term").first.hover()
    expect(page.locator(".term-tip:not([hidden])")).to_be_visible()
    shot(page, "lesson")
    answer("b1_segments", wrong=1)
    expect(page.locator(".answer-bad")).to_have_count(1)
    expect(page.get_by_text("верно", exact=True)).to_have_count(0)
    answer("b1_segments")
    expect(page.locator("#quiz .mark-done")).to_be_visible()
    shot(page, "quiz")
    page.goto(f"{url}/learn/p2_python")
    page.get_by_role("button", name="Запустить").click()
    expect(page.locator(".code-box .log")).to_contain_text("ничего не возвращает", timeout=60000)
    page.get_by_role("button", name="Проверить").click()
    expect(page.locator(".line-bad").first).to_be_visible(timeout=60000)
    page.get_by_role("button", name=re.compile("^Подсказка 1")).click()
    expect(page.locator(".hints li")).to_have_count(1)
    box = page.locator(".code-edit")
    text = box.input_value()
    for a, b in FILES["p2_python"][1]:
        assert a in text
        text = text.replace(a, b)
    box.fill(text)
    page.get_by_role("button", name="Запустить").click()  # правка сохраняется сама
    expect(page.locator(".code-box .log")).to_contain_text("на мм²", timeout=60000)
    page.get_by_role("button", name="Проверить").click()
    expect(page.get_by_text("Задание выполнено.")).to_be_visible(timeout=60000)
    page.locator("#task").scroll_into_view_if_needed()
    shot(page, "code")
    answer("p2_python")
    expect(page.locator("#quiz .mark-done")).to_be_visible()
    page.goto(f"{url}/learn")
    expect(page.locator(".unit-done")).to_have_count(2 if page.locator('a[href="/learn/p2_python"]').count() else 1)
    page.get_by_role("radio", name="Разработчик").click()
    expect(page.locator('a[href="/learn/p2_python"] .unit-done')).to_have_count(1)


def test_slow_start_of_a_training_lesson(local, page):
    """Запуск учебной копии ответил с задержкой: страница ждёт его, а не решает, что копия выключена."""
    _, url = local
    page.route("**/learn/units/*/begin", lambda r: (time.sleep(2), r.continue_()))
    page.goto(f"{url}/learn/m13_team")
    page.get_by_role("button", name="Начать урок").click()
    expect(page.locator(".training-bar")).to_be_visible(timeout=90_000)
    expect(page.locator(".dock").get_by_role("heading").first).to_be_visible()


def test_project_goes_to_another_installation(local, browser, page, tmp_path):
    """Архив скачивают на одной установке и загружают на другой: проект, карта и заключение на месте."""
    _, url = local
    p = httpx.post(f"{url}/api/v1/projects", json={"name": "Переезд", "species": "кошка", "animal": "К9"}).json()["id"]
    io.imwrite(tmp_path / "m.png", synthetic.section("L6_C", "myelin", 9)[0])
    s = httpx.post(f"{url}/api/v1/sections", files={"file": ("m.png", (tmp_path / "m.png").read_bytes())}, data={"meta": json.dumps({"name": "Срез А", "stain": "myelin", "project": p})}).json()
    j = httpx.post(f"{url}/api/v1/sections/{s['id']}/process", json={"pipeline": "myelin", "params": {"candidates": 1}}).json()[0]["id"]
    wait(lambda: httpx.get(f"{url}/api/v1/jobs/{j}").json()["state"] == "done", 60)
    assert httpx.get(f"{url}/api/v1/jobs/{j}").json()["result"]["refused"]
    page.goto(f"{url}/projects/{p}")
    page.get_by_role("button", name="Выгрузить").click()
    with page.expect_download() as got:
        page.get_by_role("dialog").get_by_role("link", name="Скачать архив").click()
    assert got.value.suggested_filename == "Переезд.zip"
    got.value.save_as(tmp_path / "п.zip")
    q, there = start(init_workspace(tmp_path / "other"))
    try:
        page.goto(f"{there}/projects")
        page.get_by_role("button", name="Загрузить архив").click()
        page.get_by_label("Файл архива").set_input_files(tmp_path / "п.zip")
        expect(page.get_by_text("Предварительная проверка")).to_be_visible()
        assert httpx.get(f"{there}/api/v1/projects").json() == []
        page.get_by_role("dialog").get_by_role("button", name="Загрузить", exact=True).click()
        d = page.get_by_role("dialog")
        expect(d.get_by_text("Новых срезов: 1")).to_be_visible()
        expect(d.get_by_text("Расчётов: 1")).to_be_visible()
        shot(page, "import")
        d.get_by_role("link", name="Переезд").click()
        page.locator(".tile", has_text="Срез А").click()
        expect(page.locator(".warning").filter(has_text="Сегмент определён неуверенно")).to_be_visible()
        expect(page.locator(".region-name")).to_have_count(0)
        page.get_by_role("link", name="Открыть карту").first.click()
        expect(page.locator(".verdict")).to_contain_text("Сегмент определён неуверенно")
        assert not page.locator(".conclusion").count()
        current = page.url.split("/")[-1]
        new = httpx.post(f"{there}/api/v1/jobs/{current}/again", json={"params": {"level_from": "L6", "level_to": "L6"}}).raise_for_status().json()
        page.goto(f"{there}/jobs/{new['id']}")
        expect(page.locator(".result .region-name").first).to_be_visible(timeout=60_000)
        page.get_by_role("button", name="Принять карту").click()
        page.get_by_role("button", name="Принять карту").click()
        expect(page.locator(".conclusion")).to_contain_text("сегмент L6")
        expect(page.locator(".known")).to_contain_text("Слои на момент принятия карты")
        page.get_by_role("button", name="Сравнить с текущими источниками").click()
        expect(page.locator(".known")).to_contain_text("Текущие версии")
        page.get_by_role("button", name="Вернуться к слоям заключения").click()
        expect(page.locator(".known")).to_contain_text("Слои на момент принятия карты")
    finally:
        q.kill()
        q.wait()


def test_computer_joins_by_code(browser, tmp_path):
    """Клиент просит, на обоих экранах один код, администратор разрешает — и клиент видит проекты сервера."""
    ws = init_workspace(tmp_path / "net")
    a = Accounts(ws / "state")
    a.create("шеф", "пароль шефа", "admin", must_change=False)
    a.close()
    p, url = start(ws, "auth: true\n")
    port = free_port()
    k = subprocess.Popen([sys.executable, "-m", "spinalatlas", "client", "--port", str(port), "--no-open"], env={**os.environ, "SPINALATLAS_CONFIG": str(tmp_path / "config"), "SPINALATLAS_LEARN": str(tmp_path / "learn")}, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        boss, guest = (browser.new_context(locale="ru-RU").new_page() for _ in range(2))
        for q in (boss, guest):
            q.set_default_timeout(20000)
        boss.goto(url)
        boss.get_by_label("Имя").fill("шеф")
        boss.get_by_label("Пароль").fill("пароль шефа")
        boss.get_by_role("button", name="Войти").click()
        expect(boss.get_by_role("button", name="Новый проект")).to_be_visible()

        def up():
            try:
                return httpx.get(f"http://127.0.0.1:{port}/api/v1/health", timeout=2).is_success
            except httpx.TransportError:
                return False
        wait(up, 40)
        guest.goto(f"http://127.0.0.1:{port}/connections")
        guest.get_by_label("Адрес сервера").fill(url)
        guest.get_by_role("button", name="Без пароля, по коду").click()
        code = guest.locator(".code-big").inner_text()
        shot(guest, "pair_guest")
        boss.get_by_role("button", name="Рассмотреть").click()
        assert boss.locator(".code-big").inner_text() == code
        shot(boss, "pair_boss")
        boss.get_by_label("Имя", exact=True).fill("lab-pc")
        boss.get_by_role("button", name="Коды совпали, разрешить").click()
        expect(guest.get_by_text("Сервер подключён")).to_be_visible()
        guest.get_by_role("link", name="Проекты").first.click()
        expect(guest.get_by_role("button", name="Новый проект")).to_be_visible()
        assert "lab-pc" in [u["name"] for u in boss.evaluate("() => fetch('/api/v1/users').then(r => r.json())")]
    finally:
        k.kill()
        p.kill()


def test_atlas_shows_pictures_and_doubts(isolated_atlas, page):
    _, url = isolated_atlas
    page.goto(f"{url}/atlas")
    expect(page.locator(".segment")).to_have_count(33)
    page.wait_for_timeout(1500)
    assert page.evaluate("() => [...document.querySelectorAll('.segment img')].slice(0, 6).every((i) => i.complete && i.naturalWidth > 0)")
    shot(page, "atlas")
    page.get_by_role("button", name=re.compile("^Проверить в первую очередь")).click()
    expect(page.locator(".segment", has_text="T9")).to_have_count(0)
    page.get_by_role("link", name=re.compile("^L5, каудальная")).click()
    expect(page.get_by_text("срезает ядро")).to_be_visible()


def test_trust_page_answers_and_checks_this_computer(isolated_atlas, page):
    ws, url = isolated_atlas
    page.goto(f"{url}/checks")
    for q in ("Какой это сегмент?", "Где проходят границы?", "Сколько нейронов?", "Верны ли площади?"):
        expect(page.get_by_role("heading", name=q)).to_be_visible()
    shot(page, "trust")
    def run_checks():
        badge = page.get_by_text("считает так же, как у разработчиков")
        page.get_by_role("button", name="Проверить", exact=True).click()
        expect(badge).to_be_hidden()
        expect(badge).to_be_visible(timeout=170_000)
        checks = httpx.get(f"{url}/api/v1/checks").raise_for_status().json()
        results = {c["name"]: c["last"] for c in checks if c["reference"]}
        assert all(r["atlas_source"] == "builtin" and not r["differs"] for r in results.values())
        return results

    before = run_checks()
    endpoint = f"{url}/api/v1/atlas/L5_C"
    original = httpx.get(endpoint).raise_for_status().json()
    body = {k: original[k] for k in ("lines", "virtual", "labels", "revision")}
    next(q for q in body["labels"] if q[0] == "VII")[0] = "CN"
    httpx.put(endpoint, json={**body, "reviewed": True}).raise_for_status()
    path = ws / "atlas_edits/regions/L5_C.geojson"
    saved = path.read_bytes()
    assert any(q["properties"]["name"] == "CN" for q in json.loads(saved)["features"])
    after = run_checks()
    assert path.read_bytes() == saved and set(before) == set(after) == {"atlas", "assign", "register"}
    def metrics(check):
        return {r["name"]: r["value"] for r in check["rows"]}

    for name in before:
        assert before[name]["job"] != after[name]["job"]
        assert metrics(before[name]) == metrics(after[name])


def test_every_lesson_opens(local, page):
    from spinalatlas.learn import catalog
    _, url = local
    for uid, u in catalog.load()["units"].items():
        page.goto(f"{url}/learn/{uid}")
        expect(page.get_by_role("heading", name=u["title"], level=1)).to_be_visible()
        page.wait_for_function("[...document.querySelectorAll('.lesson img')].every(i => { i.loading = 'eager'; return i.complete && i.naturalWidth > 0 })")
        left = page.locator(".lesson").first.inner_text()
        assert not re.search(r"\[\[|\]\]|^:::|\*\*|^\||\[!", left, re.M), (uid, left[:200])  # разметка разобрана целиком
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth"), uid


def test_pools_layer_from_a_loaded_source(local, page, tmp_path):
    """Источник загружают на странице атласа, после этого на поясничной карте есть слой пулов и ответ, чьи это мотонейроны."""
    from tests.system.test_sources import made, spread
    _, url = local
    (tmp_path / "пулы.json").write_text(json.dumps(made(), ensure_ascii=False), encoding="utf-8")
    (tmp_path / "разброс.json").write_text(json.dumps(spread(), ensure_ascii=False), encoding="utf-8")
    io.imwrite(tmp_path / "p.png", synthetic.section("L6_M", "myelin", 5)[0])
    s = httpx.post(f"{url}/api/v1/sections", files={"file": ("p.png", (tmp_path / "p.png").read_bytes())}, data={"meta": json.dumps({"name": "Срез с пулами", "stain": "myelin", "animal": "пулы", "project": cat_project(url)})}).json()
    j = httpx.post(f"{url}/api/v1/sections/{s['id']}/process", json={"pipeline": "myelin", "params": {"candidates": 1}}).json()[0]["id"]
    page.goto(f"{url}/atlas")
    page.get_by_label("Файл источника").set_input_files(tmp_path / "пулы.json")
    expect(page.locator(".sources")).to_contain_text("Придуманные пулы")
    expect(page.locator(".sources")).to_contain_text("входит в программу")
    page.goto(f"{url}/jobs/{j}")
    motor_layer = page.locator(".known > label.check").get_by_label("Где лежат мотонейроны")
    motor_layer.check(timeout=60_000)  # встроенный слой, файл для него не нужен
    expect(page.locator(".canvas .motor-zone")).to_have_count(2)
    shot(page, "motor")
    # область изогнута, её середина может лежать снаружи: берём любую точку внутри
    x, y = page.locator(".canvas .motor-zone").first.evaluate("""e => { const b = e.getBBox(), s = e.ownerSVGElement, m = e.getScreenCTM();
        for (let i = 1; i < 20; i++) for (let j = 1; j < 20; j++) { const p = s.createSVGPoint(); p.x = b.x + b.width * i / 20; p.y = b.y + b.height * j / 20; if (e.isPointInFill(p)) { const q = p.matrixTransform(m); return [q.x, q.y]; } } }""")
    page.mouse.click(x, y)
    expect(page.locator(".about-spot")).to_contain_text("лежат мотонейроны")
    motor_layer.uncheck()
    # В 0.0.4 все источники активны одновременно через чекбоксы в .known-sources
    expect(page.get_by_role("group", name="Активные источники наложения").get_by_label("Придуманные пулы")).to_be_checked()
    page.get_by_label("Мотонейронные пулы").check()
    expect(page.locator(".canvas .pool")).to_have_count(2)
    expect(page.locator(".canvas .pool-name").first).to_have_text("1")  # не римская: римскими подписаны пластины
    page.get_by_label("Второй атлас: Придуманные пулы").check()
    expect(page.locator(".canvas .border-second")).to_have_count(2)
    page.get_by_label("Какие пулы показать").select_option("m:m. ficta")
    expect(page.locator(".canvas .pool")).to_have_count(2)
    shot(page, "pools")
    b = page.locator(".canvas .pool").first.bounding_box()
    page.mouse.click(b["x"] + b["width"] / 2, b["y"] + b["height"] / 2)
    expect(page.locator(".about-spot")).to_contain_text("придуманная")
    page.goto(f"{url}/atlas")
    page.once("dialog", lambda d: d.accept())
    page.locator(".sources").get_by_role("button", name="Удалить").click()
    expect(page.locator(".sources").get_by_role("button", name="Удалить")).to_have_count(0)
    page.get_by_label("Файл источника").set_input_files(tmp_path / "разброс.json")  # источник с разбросом между животными
    expect(page.locator(".sources")).to_contain_text("Пулы с разбросом")
    page.goto(f"{url}/jobs/{j}")
    expect(page.get_by_role("group", name="Активные источники наложения").get_by_label("Пулы с разбросом")).to_be_checked(timeout=60_000)
    page.get_by_label("Мотонейронные пулы").check(timeout=60_000)
    expect(page.locator(".canvas .pool-wide")).to_have_count(0)  # у групп одна область
    page.get_by_label("Какие пулы показать").select_option(label="придуманная — у 70 % кошек")
    expect(page.locator(".canvas .pool-wide")).to_have_count(2)
    expect(page.locator(".known")).to_contain_text("пунктиром обведено место")
    shot(page, "pools-spread")
    b = page.locator(".canvas .pool").first.bounding_box()
    page.mouse.click(b["x"] + b["width"] / 2, b["y"] + b["height"] / 2)
    expect(page.locator(".about-spot")).to_contain_text("у 70 % кошек")
    page.goto(f"{url}/atlas")
    page.once("dialog", lambda d: d.accept())
    page.locator(".sources").get_by_role("button", name="Удалить").click()
    expect(page.locator(".sources").get_by_role("button", name="Удалить")).to_have_count(0)


def test_pencil_contour_and_fill_toggle(local, page, tmp_path):
    """Карандаш в редакторах контуров, границ и атласа (по умолчанию старый режим, переключение запоминается) и отключаемая заливка бабочки."""
    _, url = local
    s = drawn(url, tmp_path, "L4_M", "Для карандаша")
    # Запускаем карту по исходному автоконтуру заранее, пока проверяем редактор контуров
    j = httpx.post(f"{url}/api/v1/sections/{s['id']}/process", json={"pipeline": "myelin", "params": {"candidates": 1}}).json()[0]
    page.goto(f"{url}/sections/{s['id']}/gray")
    expect(page.locator(".border-gray.border-found.border-closed")).to_have_count(1, timeout=60_000)
    # По умолчанию — прежний режим «Точки», заливка серого вещества выключена
    expect(page.get_by_role("button", name="Точки", exact=True)).to_have_attribute("aria-pressed", "true")
    expect(page.get_by_role("button", name="Карандаш", exact=True)).to_have_attribute("aria-pressed", "false")
    fill_box = page.get_by_label("Заливка серого вещества")
    expect(fill_box).not_to_be_checked()
    expect(page.locator(".border-gray.filled")).to_have_count(0)
    fill_box.check()
    expect(page.locator(".border-gray.filled")).to_have_count(1)
    fill_box.uncheck()
    expect(page.locator(".border-gray.filled")).to_have_count(0)
    # Упрощение плотного автоконтура и отмена
    before_v = page.locator(".vertex").count()
    assert before_v > 40
    page.get_by_role("button", name="Упростить точки").click()
    after_v = page.locator(".vertex").count()
    assert 3 <= after_v < before_v
    page.keyboard.press("Control+z")
    expect(page.locator(".vertex")).to_have_count(before_v)
    # Переключение на «Карандаш» и обводка контура целиком одним движением (с небольшим перехлёстом на стыке)
    page.get_by_role("button", name="Карандаш", exact=True).click()
    expect(page.get_by_role("button", name="Карандаш", exact=True)).to_have_attribute("aria-pressed", "true")
    expect(page.locator(".vertex")).to_have_count(0)
    b = page.locator(".canvas svg").bounding_box()
    cx, cy = b["x"] + b["width"] / 2, b["y"] + b["height"] / 2
    angles = np.linspace(0, 2.08 * np.pi, 36)
    pts = [(cx + 110 * np.cos(a), cy + 80 * np.sin(a)) for a in angles]
    page.mouse.move(*pts[0])
    page.mouse.down()
    for pt in pts[1:]:
        page.mouse.move(*pt)
    page.mouse.up()
    expect(page.locator(".border-gray.border-closed:not(.border-found)")).to_have_count(1)
    expect(page.locator(".problem")).to_have_count(0)
    page.get_by_role("button", name="Сохранить").click()
    expect(page.get_by_role("status").filter(has_text="Сохранено")).to_be_visible()
    saved = httpx.get(f"{url}/api/v1/sections/{s['id']}/gray").json()["xy"]
    assert 6 <= len(saved) <= 40
    # Переключение инструмента и выключенная заливка запоминаются после перезагрузки
    page.reload()
    expect(page.get_by_role("button", name="Карандаш", exact=True)).to_have_attribute("aria-pressed", "true")
    expect(page.get_by_label("Заливка серого вещества")).not_to_be_checked()
    # Карандаш и запоминание слоя областей в редакторе границ на срезе
    wait(lambda: httpx.get(f"{url}/api/v1/jobs/{j['id']}").json()["state"] == "done", 60)
    page.goto(f"{url}/jobs/{j['id']}/borders")
    expect(page.get_by_role("button", name="Выбор", exact=True)).to_have_attribute("aria-pressed", "true")
    page.get_by_role("button", name="Карандаш", exact=True).click()
    expect(page.get_by_role("button", name="Карандаш", exact=True)).to_have_attribute("aria-pressed", "true")
    page.get_by_label("Области").uncheck()
    page.reload()
    expect(page.get_by_role("button", name="Карандаш", exact=True)).to_have_attribute("aria-pressed", "true")
    expect(page.get_by_label("Области")).not_to_be_checked()
    before_own = page.locator(".border-lines.border-own").count()
    b = page.locator(".canvas svg").bounding_box()
    page.mouse.move(b["x"] + b["width"] * 0.45, b["y"] + b["height"] * 0.45)
    page.mouse.down()
    for step in range(1, 10):
        page.mouse.move(b["x"] + b["width"] * (0.45 + 0.01 * step), b["y"] + b["height"] * (0.45 + 0.005 * step))
    page.mouse.up()
    expect(page.locator(".border-lines.border-own")).to_have_count(before_own + 1)
    # Карандаш в редакторе атласа (отдельное запоминание инструмента, по умолчанию «Выбор»)
    page.once("dialog", lambda d: d.accept())
    page.goto(f"{url}/atlas/L4_M")
    expect(page.get_by_role("button", name="Выбор", exact=True)).to_have_attribute("aria-pressed", "true")
    page.get_by_role("button", name="Карандаш", exact=True).click()
    expect(page.get_by_role("button", name="Карандаш", exact=True)).to_have_attribute("aria-pressed", "true")
    page.reload()
    expect(page.get_by_role("button", name="Карандаш", exact=True)).to_have_attribute("aria-pressed", "true")


def test_project_shows_all_sections_and_map_fill_persists(local, page, tmp_path):
    """На странице проекта сразу видны все срезы без кнопки «Все», а отключение «Цвет пластин» сохраняется между картой и срезом."""
    _, url = local
    pid = httpx.post(f"{url}/api/v1/projects", json={"name": "Все срезы", "species": "кошка", "age_group": "adult", "stain": "myelin"}).json()["id"]
    first_id = None
    for n in range(1, 7):
        f = tmp_path / f"s{n}.png"
        io.imwrite(f, synthetic.section("L4_M", "myelin", 100 + n)[0])
        sec = httpx.post(f"{url}/api/v1/sections", files={"file": (f.name, f.read_bytes())}, data={"meta": json.dumps({"name": f"срез {n}", "stain": "myelin", "project": pid})}).json()
        if first_id is None:
            first_id = sec["id"]
    page.goto(f"{url}/projects/{pid}")
    expect(page.locator(".tile")).to_have_count(6)
    expect(page.get_by_role("link", name="Все", exact=True)).to_have_count(0)
    page.get_by_label("Найти срез").fill("срез 5")
    expect(page.locator(".tile")).to_have_count(1)
    page.get_by_label("Найти срез").fill("")
    expect(page.locator(".tile")).to_have_count(6)
    # Отключение «Цвет пластин» на карте сохраняется и на странице среза
    j = httpx.post(f"{url}/api/v1/sections/{first_id}/process", json={"pipeline": "myelin", "params": {"candidates": 1}}).json()[0]
    wait(lambda: httpx.get(f"{url}/api/v1/jobs/{j['id']}").json()["state"] == "done", 60)
    page.goto(f"{url}/jobs/{j['id']}")
    fill_cb = page.get_by_label("Цвет пластин")
    expect(fill_cb).to_be_checked()
    fill_cb.uncheck()
    expect(page.locator(".result svg path[fill-opacity]")).to_have_count(0)
    page.goto(f"{url}/sections/{first_id}")
    expect(page.get_by_label("Цвет пластин")).not_to_be_checked()
    assert page.locator(".whole svg path.border").first.evaluate("e => e.style.fill") == "none"
    page.get_by_label("Показать карту").uncheck()
    expect(page.locator(".whole svg path.border")).to_have_count(0)
    page.reload()
    expect(page.get_by_label("Показать карту")).not_to_be_checked()
