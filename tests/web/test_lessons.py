"""Каждый урок основного курса проходится в браузере по его же шагам: на клиенте, где нет ни сервера, ни нейросетей."""
import json
import os
import re
import subprocess
import sys

import httpx
import numpy as np
import psutil
import pytest
from shapely.geometry import shape

from spinalatlas.learn import catalog, demo_nets, samples
from tests.system.test_worker import free_port, wait
from tests.web.test_ui import browser, shot  # noqa: F401  браузер общий

pytest.importorskip("playwright")
from playwright.sync_api import expect  # noqa: E402

UNITS = catalog.load()["units"]
SLOW = 60_000


@pytest.fixture(scope="module")
def base(tmp_path_factory):
    """Клиент без единого подключения к серверу."""
    root, port = tmp_path_factory.mktemp("курс"), free_port()
    env = {**os.environ, "SPINALATLAS_LEARN": str(root / "learn"), "SPINALATLAS_CONFIG": str(root / "config"), "SPINALATLAS_HOME": str(root / "нет"), "PYTHONIOENCODING": "utf-8"}
    p = subprocess.Popen([sys.executable, "-m", "spinalatlas", "client", "--no-open", "--port", str(port)], env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    url = f"http://127.0.0.1:{port}"

    def ready():
        assert p.poll() is None
        try:
            return httpx.get(f"{url}/api/v1/health", timeout=2).status_code == 200
        except httpx.TransportError:
            return False
    wait(ready, 60)
    yield root / "learn", url
    tree = psutil.Process(p.pid).children(recursive=True)
    p.kill()
    _, alive = psutil.wait_procs(tree, timeout=30)
    assert not alive, f"остались процессы: {alive}"


@pytest.fixture
def page(browser):  # noqa: F811
    c = browser.new_context(viewport={"width": 1640, "height": 980}, locale="ru-RU", color_scheme="light")
    pg, errors = c.new_page(), []
    pg.on("pageerror", lambda e: errors.append(str(e)))
    pg.set_default_timeout(20000)
    yield pg
    c.close()
    assert not errors, errors


class Learner:
    def __init__(self, page, base, uid):
        self.p, (self.root, self.url), self.uid = page, base, uid
        page.goto(f"{self.url}/learn/{uid}")
        page.get_by_role("button", name=re.compile("Начать урок|Пройти ещё раз")).click()
        self.dock = page.locator(".dock")
        # Подготовка этих уроков включает восемь расчётов. Copy.wait даёт серии до 240 секунд.
        preparation = 240_000 if uid in ("m9_series", "m10_animals") else SLOW
        expect(self.dock.get_by_role("heading", name=UNITS[uid]["title"])).to_be_visible(timeout=preparation)
        expect(page.locator(".training-bar")).to_be_visible()
        self.main = page.locator("main")

    def go(self, name, n=0):
        """Ссылка в тексте урока."""
        self.dock.get_by_role("button", name=name).nth(n).click()

    def button(self, name, **kw):
        return self.main.get_by_role("button", name=name, exact=True, **kw)

    def dialog(self):
        return self.p.get_by_role("dialog")

    def truth(self, name):
        return samples.truth(self.root, f"{name}.png")

    def api(self, path):
        return httpx.get(f"{self.url}/training/api/v1{path}", timeout=30).json()

    def verdict(self, text):
        expect(self.p.locator(".verdict")).to_contain_text(text, timeout=SLOW)

    def recount(self):
        """Пересчитать из окна «Исправить» и дождаться новой карты."""
        old = self.p.url.split("?")[0]
        self.dialog().get_by_role("button", name="Пересчитать").click()
        self.p.wait_for_url(lambda u: u.split("?")[0] != old)
        job = self.p.url.split("?")[0].split("/")[-1]  # в первый миг на экране ещё прежняя карта
        wait(lambda: self.api(f"/jobs/{job}")["state"] == "done", 90)
        expect(self.p.locator(".verdict")).to_be_visible(timeout=SLOW)

    def compute(self):
        """Со страницы среза: рассчитать и открыть карту."""
        self.button("Рассчитать").click()
        self.dialog().get_by_role("button", name="Рассчитать").click()
        self.open_map()

    def open_map(self):
        self.main.get_by_role("link", name="Открыть карту", exact=True).last.click(timeout=SLOW)
        expect(self.p.locator(".verdict")).to_be_visible(timeout=SLOW)

    def accept(self):
        btn = self.main.get_by_role("button", name=re.compile(r"^Принять карту"))
        btn.click()
        btn.click()
        expect(self.p.locator(".conclusion")).to_contain_text("Отозвать")

    # --- холст ---
    def screen(self, xy):
        """Где на экране точка снимка."""
        return self.p.evaluate("([x, y]) => { const m = document.querySelector('.canvas svg > g').getScreenCTM(); return [m.a * x + m.e, m.d * y + m.f]; }", [float(v) for v in xy])

    def scale(self):
        return self.p.evaluate("() => document.querySelector('.canvas svg > g').getScreenCTM().a")

    def zoom(self, xy, k=1.6):
        for _ in range(30):
            if self.scale() >= k:
                break
            self.p.mouse.move(*self.screen(xy))
            self.p.mouse.wheel(0, -300)
            self.p.wait_for_timeout(15)
        b = self.p.locator(".canvas svg").bounding_box()  # подвинуть точку в середину: у края её мог бы закрыть урок
        x, y = self.screen(xy)
        self.p.mouse.move(b["x"] + b["width"] / 2, b["y"] + b["height"] / 2)
        return x, y

    def draw(self, ring, turns=(0, 0, 0)):
        """Обвести контур щелчками по точкам ring (в пикселях показанного снимка)."""
        self.button("Начать заново").click()
        put = []
        for q in ring:
            at = self.screen(q)
            if all(np.hypot(at[0] - a[0], at[1] - a[1]) > 13 for a in put):
                put.append(at)
                self.p.mouse.click(*at)
        self.p.keyboard.press("Enter")
        expect(self.p.locator(".border-gray.border-closed:not(.border-found)")).to_have_count(1)

    def save(self):
        self.button("Сохранить").click()
        expect(self.p.get_by_role("status").filter(has_text="Сохранено").first).to_be_visible()

    # --- зачёт ---
    def quiz(self):
        for i, q in enumerate(UNITS[self.uid]["quiz"]):
            good = next(o["text"] for o in q["options"] if o.get("right"))
            self.dock.locator("#quiz fieldset").nth(i).get_by_label(good, exact=True).check()
        if UNITS[self.uid]["quiz"]:
            self.dock.get_by_role("button", name="Ответить").click()

    def passes(self):
        self.dock.get_by_role("button", name="Проверить", exact=True).click()
        expect(self.dock.get_by_role("button", name="Проверить", exact=True)).to_be_enabled(timeout=30000)
        assert self.dock.get_by_text("Задание выполнено.", exact=True).count() == 1, "\n".join(self.dock.locator(".check-lines li").all_inner_texts())
        self.quiz()
        expect(self.dock.locator("header + h2 .mark-done")).to_be_visible()

    def fails(self, text):
        self.dock.get_by_role("button", name="Проверить", exact=True).click()
        expect(self.dock.locator(".line-bad", has_text=text).first).to_be_visible()


def ring_of(truth, points=60):
    g = shape(truth["gray_matter"])
    g = max(getattr(g, "geoms", [g]), key=lambda q: q.area).simplify(6)
    return np.array(g.segmentize(g.length / points).exterior.coords)[:-1]


def test_m1_first(page, base):
    w = Learner(page, base, "m1_first")
    w.fails("Учебного снимка в проекте пока нет")
    w.go("Проекты")
    w.button("Новый проект").click()
    w.dialog().get_by_label("Название").fill("Моя первая кошка")
    w.dialog().get_by_label("Возраст животного").select_option("adult")
    w.dialog().get_by_role("button", name="Создать проект").click()
    w.button("Загрузить снимки").click()
    d = w.dialog()
    d.get_by_role("button", name="cat1-1.png").click()
    d.get_by_label("Окраска").select_option("myelin")
    d.get_by_label("Масштаб").fill("4")
    shot(page, "lesson_upload")
    d.get_by_role("button", name="Загрузить снимки").click()
    w.compute()
    w.verdict("сегмент L4")
    shot(page, "lesson_dock")
    w.passes()
    page.reload()  # урок и зачёт переживают перезагрузку страницы
    expect(w.dock.locator("header + h2 .mark-done")).to_be_visible()
    w.dock.get_by_role("button", name="Свернуть").click()
    expect(page.locator(".dock-tab")).to_be_visible()
    page.goto(f"{w.url}/learn")
    expect(page.get_by_text("Пройдено 1 из 14")).to_be_visible()


def test_m2_pictures(page, base):
    w = Learner(page, base, "m2_pictures")
    w.go("проект «Кошка 2»")
    w.button("Загрузить снимки").click()
    d = w.dialog()
    for n in ("cat2-1.png", "cat2-2.png"):
        d.get_by_role("button", name=n).click()
    d.get_by_label("Окраска").select_option("myelin")
    d.get_by_role("button", name="Загрузить снимки").click()
    expect(d).to_have_count(0)
    w.main.locator(".tile", has_text="cat2-1").first.click()
    w.main.get_by_role("link", name="Измерить по линейке").click()
    page.wait_for_url(lambda u: u.endswith("/scale"))  # на странице среза тоже есть снимок
    expect(w.main.get_by_label("Длина")).to_be_visible()
    ends = w.truth("cat2-1")["bar"]["ends"]
    w.zoom(ends[1], 1.2)  # правый конец у края снимка остаётся на месте, левый уходит внутрь
    for q in ends:
        page.mouse.click(*w.screen(q))
    w.main.get_by_label("Длина линейки").fill("1000")
    w.button("Сохранить").click()
    expect(w.main.get_by_role("heading", name="cat2-1")).to_be_visible()
    w.fails("Второй срез снят при том же увеличении")
    w.go("проект «Кошка 2»")
    w.main.locator(".tile", has_text="cat2-2").first.click()
    w.button("Изменить сведения").click()
    w.dialog().get_by_label("Масштаб").fill("5")
    w.dialog().get_by_label("Поворот").select_option("2")
    w.dialog().get_by_role("button", name="Сохранить").click()
    expect(w.dialog()).to_have_count(0)
    w.passes()


def test_m3_contour(page, base):
    w = Learner(page, base, "m3_contour")
    w.go("карту испорченного среза")
    expect(page.locator(".verdict")).to_be_visible()
    w.button("Исправить").first.click()
    w.dialog().get_by_role("link", name="Открыть и поправить").click()
    expect(page.locator(".border-gray.border-found")).to_have_count(1, timeout=20_000)  # контур ищется в это время
    w.draw(ring_of(w.truth("cat3-1")))
    w.save()
    w.fails("Контур сохранён, но карта ещё прежняя")
    w.main.get_by_role("link", name="Назад к карте").click()
    w.recount()
    w.verdict("сегмент C6")
    w.passes()


def test_m4_level(page, base):
    w = Learner(page, base, "m4_level")
    w.go("карту среза А")
    w.verdict("сегмент L5")
    w.accept()
    w.go("карту среза Б")
    w.verdict("сегмент не определён")
    w.go("срезу Б")
    expect(w.main.get_by_text("По протоколу взят из L2–L3")).to_be_visible()
    w.go("карту среза Б")
    w.button("Исправить").first.click()
    w.dialog().get_by_role("checkbox", name="Сегмент известен из протокола").check()
    w.dialog().get_by_role("combobox", name="до", exact=True).select_option("L3")
    w.dialog().get_by_role("combobox", name="от", exact=True).select_option("L2")
    w.recount()
    expect(w.main.get_by_text("Выбор сегмента ограничен человеком: L2–L3")).to_be_visible()
    w.accept()
    w.passes()


def test_m5_map(page, base):
    w = Learner(page, base, "m5_map")
    w.go("карту среза")
    expect(page.locator(".verdict")).to_be_visible()
    first = page.url.split("/")[-1]
    w.main.get_by_label("Вариант уровня").select_option(index=1)
    w.button("Исправить").first.click()
    w.dialog().locator("input[name=position]").nth(2).check()
    w.recount()
    expect(w.main.get_by_text("Карта построена по варианту, который выбрал человек")).to_be_visible()
    w.main.get_by_label("Сравнить с…").select_option(first)
    expect(w.main.get_by_role("heading", name="Сравнение расчётов")).to_be_visible()
    w.passes()


def test_m6_modes(page, base):
    w = Learner(page, base, "m6_modes")
    w.go("карту среза")
    expect(page.locator(".verdict")).to_be_visible()
    w.button("Исправить").first.click()
    w.dialog().locator("input[name=position]").nth(2).check()
    w.recount()
    w.go("первой карте")
    expect(w.main.get_by_text("Карта построена по варианту")).to_have_count(0)
    w.button("Исправить").first.click()
    w.dialog().get_by_role("radio", name=re.compile("Двигать границы")).check()
    w.dialog().get_by_role("button", name="Перейти к границам").click()
    expect(w.main.get_by_text("Замечаний нет")).to_be_visible()
    seam = w.truth("cat6-1")["seam"]
    # граница, ближайшая к видимой линии: щёлкнуть по ней, затем уложить точку за точкой
    near = """([x, y]) => { let best = [1e9]; const inv = document.querySelector('.canvas svg > g').getScreenCTM();
        for (const e of document.querySelectorAll('.border-lines%s')) { const n = e.getTotalLength(); for (let s = 0; s <= n; s += 1) { const p = e.getPointAtLength(s); if (Math.abs(p.x - x) < 2.5 && Math.abs(p.y - y) < best[0]) best = [Math.abs(p.y - y), inv.a * p.x + inv.e, inv.d * p.y + inv.f]; } }
        return best; }"""
    w.zoom(seam[20], 1.5)
    page.mouse.click(*page.evaluate(near % "", seam[20])[1:])
    expect(page.locator(".border-lines.picked")).to_have_count(1)
    for k in (20, 10, 30, 5, 35, 1, 38, 15, 25):
        at = page.evaluate(near % ".picked", seam[k])
        if at[0] > 1e8 or not 250 < at[1] < 1180:
            continue
        page.mouse.click(*at[1:])  # вставить точку
        page.mouse.move(*at[1:])
        page.mouse.down()
        to = w.screen(seam[k])
        page.mouse.move(to[0], (to[1] + at[2]) / 2 + 2)
        page.mouse.move(*to)
        page.mouse.up()
    w.main.get_by_label("Почему сдвинуто").fill("граница видна на снимке")
    shot(page, "lesson_borders")
    old = page.url
    w.button("Пересчитать").click()
    page.wait_for_url(lambda u: u != old)
    expect(w.main.locator(".note", has_text="Границы правил человек")).to_be_visible(timeout=SLOW)
    w.button("Повторить").click()
    expect(w.main.get_by_text("Результат совпал с исходным полностью")).to_be_visible(timeout=SLOW)
    w.passes()


def test_m7_neurons(page, base):
    w = Learner(page, base, "m7_neurons")
    w.go("карту")
    expect(page.locator(".verdict")).to_be_visible(timeout=SLOW)
    w.fails("не похоже на размер клеток")
    w.go("срезу")
    w.button("Рассчитать").click()
    d = w.dialog()
    d.get_by_role("radio", name=re.compile("^Нейроны по пластинам Поиск")).check()
    d.get_by_text("Параметры", exact=True).click()
    d.get_by_label("Диаметр клетки для Cellpose, пиксели").fill("12")
    d.get_by_role("button", name="Рассчитать").click()
    sid = page.url.split("/")[-1]
    wait(lambda: sum(j["state"] == "done" and j["type"] == "section.neurons" for j in w.api(f"/jobs?section={sid}")) == 2, 90)
    page.reload()
    w.open_map()
    w.button("Исправить").first.click()
    w.dialog().get_by_role("link", name="Добавить, убрать или отметить спорные").click()
    expect(w.main.get_by_text("Это нашла программа")).to_be_visible()
    t = w.truth("cat7-1")
    count = int(re.search(r"уверенных (\d+)", w.main.locator(".tools").inner_text()).group(1))
    for at in [[q["x"], q["y"]] for q in demo_nets.missed(t)] + t["specks"]:
        w.zoom(at, 2.2)
        page.mouse.click(*w.screen(at))
        w.button("Показать целиком").click()
    expect(w.main.get_by_text(f"уверенных {count + 5 - 4}, спорных 0")).to_be_visible()
    w.save()
    w.main.get_by_role("link", name="Назад к карте").click()
    w.dialog().get_by_role("radio", name="взять отмеченные человеком").check()
    w.recount()
    w.passes()


def test_m8_conclusion(page, base):
    w = Learner(page, base, "m8_conclusion")
    w.go("карту среза")
    w.accept()
    w.button("Рисунок для статьи").click()
    with page.expect_download():
        w.dialog().get_by_role("button", name="Сохранить PNG").click()
    page.keyboard.press("Escape")
    w.go("Итоги проекта")
    with page.expect_download():
        w.main.get_by_role("link", name="Скачать таблицу").click()
    w.passes()


def test_m9_series(page, base):
    w = Learner(page, base, "m9_series")
    w.go("Серию")
    w.button("Добавить все, по названиям").click()
    row = w.main.get_by_role("row", name=re.compile("стекло 23"))
    expect(w.main.locator("table tbody tr")).to_have_count(8)
    recount = row.get_by_role("button", name=re.compile("^Пересчитать как"))
    expected = recount.inner_text().split()[-1]
    with page.expect_response(lambda r: r.request.method == "POST" and r.url.endswith("/jobs/again/batch")) as started:
        recount.click()
    assert started.value.status == 201
    item, = started.value.request.post_data_json["items"]
    assert item["age_check"]
    queued, = started.value.json()
    job = queued["id"]
    result = wait(lambda: (q := w.api(f"/jobs/{job}"))["state"] == "done" and q["result"], 90)
    assert result["limit"] == [expected, expected] and result["level"] == expected
    expect(recount).to_have_count(0, timeout=SLOW)
    shot(page, "lesson_series")
    row.get_by_role("link", name="стекло 23").click()
    w.accept()
    w.go("Итоги")
    with page.expect_download():
        w.main.get_by_role("link", name="Скачать таблицу").click()
    w.passes()


def test_m10_animals(page, base):
    w = Learner(page, base, "m10_animals")
    w.go("её проект")
    w.button("Изменить сведения").click()
    w.dialog().get_by_label("Группа").fill("опыт")
    w.dialog().get_by_role("button", name="Сохранить").click()
    expect(w.dialog()).to_have_count(0)
    w.go("Сравнение животных")
    w.main.get_by_label("Показатель").select_option("density")
    w.main.get_by_label("Сегменты от").select_option("L5")
    w.main.get_by_label(re.compile("^до")).select_option("L6")
    expect(w.main.locator(".small-plots .chart").first).to_be_visible()
    page.wait_for_timeout(500)
    v = httpx.get(f"{w.url}/training/api/v1/animals", params={"metric": "density", "grouped": True, "level_from": "L5", "level_to": "L6"}).json()["animals"]
    by = {g: [a["values"]["вентральный рог"]["value"] for a in v if a["group"] == g] for g in ("контроль", "опыт")}
    assert len(by["опыт"]) == 2 and max(by["опыт"]) < 0.8 * min(by["контроль"])  # то, что должен увидеть ученик, на графике есть
    shot(page, "lesson_animals")
    w.passes()


def test_m11_trust(page, base):
    w = Learner(page, base, "m11_trust")
    w.go("Проверку поиска нейронов")
    t = w.truth("cat14-1")
    cells = np.array([[q["x"], q["y"]] for q in t["neurons"]])
    big = np.array([[q["x"], q["y"]] for q in t["neurons"] if q["region"] in ("VIII", "IX")])
    gap = lambda a: min((np.hypot(*(p - q)) for i, p in enumerate(a) for q in a[:i]), default=0)
    size, box = 420, None
    for c in big[np.random.default_rng(0).permutation(len(big))]:  # место, где клеток достаточно и они не слиплись
        inside = cells[(np.abs(cells - c) < size / 2 - 6).all(1)]
        edge = cells[(np.abs(cells - c) < size / 2 + 10).all(1)]
        if 16 <= len(inside) <= 40 and len(edge) - len(inside) <= 3 and gap(inside) > 14:
            box = c
            break
    assert box is not None
    expect(page.locator(".canvas svg image").first).to_be_visible()
    a, b = w.screen(box - size / 2), w.screen(box + size / 2)
    page.mouse.move(*a)
    page.mouse.down()
    page.mouse.move(*b, steps=6)
    page.mouse.up()
    expect(page.locator(".area text")).to_have_text("У1")
    page.wait_for_timeout(200)  # участок сам показан крупно
    r = page.evaluate("() => { const e = document.querySelector('.area rect'); return ['x', 'y', 'width', 'height'].map((k) => +e.getAttribute(k)); }")
    inside = [q for q in cells if r[0] <= q[0] < r[0] + r[2] and r[1] <= q[1] < r[1] + r[3]]
    for q in inside:
        page.mouse.click(*w.screen(q))
    w.save()
    expect(w.main.locator(".score-f1")).to_be_visible()
    shot(page, "lesson_score")
    w.passes()


def test_m12_atlas(page, base):
    w = Learner(page, base, "m12_atlas")
    w.go("карту среза")
    expect(page.locator(".verdict")).to_be_visible()
    w.go("эту позицию в атласе")
    expect(w.main.get_by_text("Замечаний нет")).to_be_visible()
    at = page.evaluate("""() => { const e = [...document.querySelectorAll('.border-lines')].sort((a, b) => b.getTotalLength() - a.getTotalLength())[0];
        const p = e.getPointAtLength(e.getTotalLength() / 2).matrixTransform(e.getScreenCTM()); return [p.x, p.y]; }""")
    page.mouse.click(*at)
    v = page.evaluate("""([x, y]) => { const q = [...document.querySelectorAll('.vertex')].map((e) => { const b = e.getBoundingClientRect(); return [b.x + b.width / 2, b.y + b.height / 2]; });
        return q.sort((a, b) => Math.hypot(a[0] - x, a[1] - y) - Math.hypot(b[0] - x, b[1] - y))[0]; }""", at)
    page.mouse.move(*v)
    page.mouse.down()
    page.mouse.move(v[0] + 5, v[1] + 3, steps=3)
    page.mouse.up()
    w.button("Сохранить черновик").click()
    expect(page.get_by_role("status").filter(has_text="Сохранено").first).to_be_visible()
    w.go("карте")
    w.main.locator(".warning", has_text="Карта устарела").get_by_role("button", name="Исправить").click()
    w.recount()
    w.fails("Верните встроенную обводку")
    assert w.dock.locator(".line-ok").count() == 2, w.dock.locator(".check-lines").inner_text()
    w.go("позицию", 1)
    w.button("Вернуть встроенную").click()
    w.dialog().get_by_role("button", name="Вернуть встроенную", exact=True).click()
    expect(w.button("Вернуть встроенную")).to_have_count(0)
    w.passes()


def test_m13_team(page, base):
    w = Learner(page, base, "m13_team")
    w.go("Очередь расчётов")
    w.button("С ошибкой").click()
    w.main.get_by_role("link", name=re.compile("Упавший расчёт")).click()
    expect(w.main.locator(".problem")).to_contain_text("повернуть ещё на 90° против часовой стрелки")
    w.go("срезу")
    w.button("Изменить сведения").click()
    w.dialog().get_by_label("Поворот").select_option("1")
    w.dialog().get_by_role("button", name="Сохранить").click()
    expect(w.dialog()).to_have_count(0)
    w.compute()
    expect(page.locator(".verdict")).to_contain_text(re.compile("сегмент L[345]"))
    w.go("Доступ из сети")
    w.button("Открыть доступ").click()
    w.main.get_by_label("Имя").fill("хозяйка")
    w.main.get_by_label("Пароль").fill("учебный пароль")
    w.button("Открыть доступ").click()
    expect(w.main.get_by_text("http://192.168.1.20:8420")).to_be_visible()
    w.passes()


def test_m14_final(page, base):
    w = Learner(page, base, "m14_final")
    w.main.get_by_role("button", name="Новый проект").click()
    w.dialog().get_by_label("Название").fill("Незнакомка")
    w.dialog().get_by_label("Возраст животного").select_option("unknown")
    w.dialog().get_by_role("button", name="Создать проект").click()
    w.button("Загрузить снимки").click()
    d = w.dialog()
    for name in ("final-1", "final-2", "final-3b"):
        d.get_by_role("button", name=f"{name}.png").click()
    d.get_by_label("Окраска").select_option("myelin")
    d.get_by_label("Масштаб").fill("4")
    d.get_by_role("button", name="Загрузить снимки").click()
    expect(d).to_have_count(0)
    project = page.url
    # Урок допускает соседний сегмент. Принять можно лишь сегмент рассчитанной карты.
    for n, allowed in ((1, "C7|C8|T1"), (2, "L[456]"), (3, "L[345]")):
        page.goto(project)
        w.main.locator(".tile", has_text=f"final-{n}").first.click()
        if n == 2:
            w.button("Изменить сведения").click()
            w.dialog().get_by_label("Поворот").select_option("1")
            w.dialog().get_by_role("button", name="Сохранить").click()
            expect(w.dialog()).to_have_count(0)
        if n == 3:
            w.main.get_by_role("link", name="Контуры", exact=True).click()
            expect(page.locator(".canvas svg image").first).to_be_visible(timeout=SLOW)
            w.draw(ring_of(w.truth("final-3b")))
            w.save()
            w.main.get_by_role("link", name="Назад", exact=True).click()
        w.compute()
        w.accept()
        expect(page.locator(".conclusion")).to_contain_text(re.compile(rf"сегмент ({allowed})\b"))
    page.goto(f"{project}/summary")
    with page.expect_download():
        w.main.get_by_role("link", name="Скачать таблицу").click()
    w.passes()
    assert json.loads(httpx.get(f"{w.url}/api/v1/learn/units/m14_final").text)["task_done"]
