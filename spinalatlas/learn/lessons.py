"""Уроки в учебной копии: что приготовить заранее и как проверить сделанное. Ответы известны точно, снимки нарисованы программой.

Проверка смотрит на состояние копии самого ученика, поэтому чужая работа зачётом не становится.
"""
from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable
from urllib.parse import parse_qs, urlsplit

import httpx
import numpy as np
from shapely.geometry import LineString, Point, Polygon, shape

from ..core import io
from ..core.segments import SEGMENTS
from . import samples
from .demo_nets import RIGHT_PX, missed

API = "/api/v1"


class Trouble(RuntimeError):
    """Материалы урока не приготовились."""


class Copy:
    """Учебная копия глазами урока."""

    def __init__(self, url: str, root: Path, say: Callable[[str], None] = lambda _: None, seen: Callable[[], list[str]] = list):
        self.http, self.root, self.say, self.seen = httpx.Client(base_url=url + API, timeout=120), root, say, seen

    def get(self, path: str, **params):
        r = self.http.get(path, params=params or None)
        return r.json() if r.status_code == 200 else None

    def send(self, method: str, path: str, body: dict | None = None):
        r = self.http.request(method, path, json=body or {})
        if r.status_code >= 400:
            raise Trouble(f"{path}: {r.text[:300]}")
        return r.json() if r.content else None

    # --- приготовить ---
    def project(self, name: str, **meta) -> str:
        """Проект с этим названием; у готового ничего не меняется: ученик мог его уже поправить."""
        old = next((p for p in self.get("/projects") or [] if p["name"] == name), None)
        return (old or self.send("POST", "/projects", {"name": name, "species": "кошка", **meta}))["id"]

    def section(self, sample: str, project: str, name: str, **meta) -> dict:
        got = self.find(sample)
        if got and got["project"] != project:
            raise Trouble(f"Учебный снимок {sample}.png уже находится в другом проекте. Сначала верните его в исходный проект.")
        if got is None:
            p = samples.sample(self.root, f"{sample}.png")
            r = self.http.post("/sections", files={"file": (f"{sample}.png", p.read_bytes())}, data={"meta": json.dumps({"name": name, "project": project, **meta})})
            if r.status_code != 201:
                raise Trouble(r.text[:300])
            got = r.json()
        return got

    def compute(self, s: dict, pipeline: str = "myelin", cells: dict | None = None, **params) -> list[str]:
        """Ставит расчёт, если его ещё не было. Возвращает номера задач."""
        done = [j["id"] for j in self.jobs(s) if j["state"] != "cancelled"]
        return done[-1:] if done else [j["id"] for j in self.send("POST", f"/sections/{s['id']}/process", {"pipeline": pipeline, "params": params, "cells": cells or {}})]

    def wait(self, ids: list[str], text: str, timeout: float = 240, may_fail: bool = False) -> None:
        end = time.monotonic() + timeout
        while True:
            states = [(self.get(f"/jobs/{i}") or {}).get("state") for i in ids]
            left = sum(s in ("queued", "waiting", "running") for s in states)
            self.say(f"{text}: {len(ids) - left} из {len(ids)}" if len(ids) > 1 else text)
            if not left:
                if not may_fail and any(s != "done" for s in states):
                    raise Trouble("учебный расчёт не удался, начните учебную копию заново")
                return
            if time.monotonic() > end:
                raise Trouble("учебные расчёты идут слишком долго; закройте другие программы и попробуйте ещё раз")
            time.sleep(0.4)

    def accept(self, s: dict, level: str) -> None:
        now = self.get(f"/sections/{s['id']}")
        last = self.last(s)
        if not now["conclusion"] and last:
            self.send("PUT", f"/sections/{s['id']}/conclusion", {"job": last["id"], "level": level, "base": now["conclusion_revision"]})

    # --- посмотреть ---
    def find(self, sample: str) -> dict | None:
        """Срез, загруженный из этого учебного файла, как бы его ни назвали."""
        want = io.sha256(samples.sample(self.root, f"{sample}.png"))
        return next((s for s in self.get("/sections") or [] if s["sha256"] == want), None)

    def jobs(self, s: dict | None) -> list[dict]:
        return self.get("/jobs", section=s["id"], limit=200) or [] if s else []

    def maps(self, s: dict | None) -> list[dict]:
        """Готовые карты среза, новые первыми, без повторов."""
        return [j for j in self.jobs(s) if j["state"] == "done" and j["type"].startswith("section.") and not j["extra"].get("repeat_of")]

    def last(self, s: dict | None) -> dict | None:
        return next(iter(self.maps(s)), None)

    def truth(self, sample: str) -> dict:
        return samples.truth(self.root, f"{sample}.png")


@dataclass(frozen=True)
class Lesson:
    start: str  # страница, с которой удобно начать; {имена} — из prepare
    prepare: Callable[[Copy], dict]
    check: Callable[[Copy], list[dict]]
    files: tuple[str, ...] = field(default=())  # снимки, которые ученик загружает сам


LESSONS: dict[str, Lesson] = {}


def lesson(uid: str, start: str, files: tuple[str, ...] = ()):
    def add(cls):
        LESSONS[uid] = Lesson(start, cls.prepare, cls.check, files)
        return cls
    return add


def line(ok, good: str, bad: str) -> dict:
    return {"ok": bool(ok), "text": good if ok else bad}


def performed(events: list[str], path: str, method: str = "GET", **params: str) -> bool:
    """Засчитываем действие с нужным объектом и параметрами, даже если изменился порядок параметров."""
    for event in events:
        verb, _, url = event.partition(" ")
        target = urlsplit(url)
        if verb == method and target.path == path:
            query = parse_qs(target.query)
            if all(query.get(k) == [v] for k, v in params.items()):
                return True
    return False


def near(level: str | None, want: str, by: int = 1) -> bool:
    return level in SEGMENTS and abs(SEGMENTS.index(level) - SEGMENTS.index(want)) <= by


def links(**ids) -> dict:
    at = {"project": "/projects/{}", "section": "/sections/{}", "result": "/jobs/{}", "sections": "/projects/{}/sections", "series": "/projects/{}/series", "summary": "/projects/{}/summary"}
    return {k: at.get(k.rstrip("0123456789"), "/sections/{}").format(v) for k, v in ids.items()}


@lesson("m1_first", "/projects", ("cat1-1",))
class First:
    @staticmethod
    def prepare(c: Copy) -> dict:
        samples.sample(c.root, "cat1-1.png")
        return {}

    @staticmethod
    def check(c: Copy) -> list[dict]:
        s = c.find("cat1-1")
        if s is None:
            return [line(False, "", "Учебного снимка в проекте пока нет. Создайте проект и загрузите снимок из списка учебных.")]
        details = c.get("/sections/" + s["id"]) or s
        job = c.last(s)
        mapped = False
        if job and not (job.get("result") or {}).get("refused"):
            url = f"/jobs/{job['id']}"
            inputs = c.get(url + "/inputs") or {}
            if inputs.get("recorded") and inputs.get("stale") == []:
                mapped = bool((c.get(url + "/map") or {}).get("regions"))
        return [line(True, f"Срез загружен в проект «{details.get('project_name', s['name'])}».", ""),
                line(details.get("age_group") == "adult", "Возраст указан верно.", "В сведениях проекта укажите возраст животного «взрослое»."),
                line(s["stain"] == "myelin", "Окраска указана верно.", "Окраска: белое вещество на снимке тёмное, это миелин. Исправьте её кнопкой «Изменить сведения»."),
                line(s["um_per_px"] == 4, "Масштаб указан верно.", "Масштаб: в задании назван 4 мкм на пиксель."),
                line(mapped, "Карта пластин построена.", "Нужна карта пластин для текущих данных. Проверьте вид животного и сведения о срезе, нажмите «Рассчитать» и дождитесь результата.")]


@lesson("m2_pictures", "{project}", ("cat2-1", "cat2-2"))
class Pictures:
    @staticmethod
    def prepare(c: Copy) -> dict:
        for n in ("cat2-1", "cat2-2"):
            samples.sample(c.root, f"{n}.png")
        return links(project=c.project("Кошка 2", animal="2"))

    @staticmethod
    def check(c: Copy) -> list[dict]:
        a, b = c.find("cat2-1"), c.find("cat2-2")
        if not a or not b:
            return [line(False, "", f"Загружено снимков: {bool(a) + bool(b)} из 2. Оба учебных снимка можно выбрать сразу.")]
        good = lambda s: s["um_per_px"] and abs(s["um_per_px"] / 5 - 1) < 0.04
        return [line(a["project"] == b["project"], "Оба среза в одном проекте.", "Срезы одного животного должны быть в одном проекте. Проект меняется в сведениях о срезе."),
                line(a["stain"] == b["stain"] == "myelin", "Окраска указана.", "Укажите окраску обоих срезов: миелин."),
                line(good(a), "Масштаб первого среза измерен верно.", "Масштаб среза с линейкой пока неверен. Откройте «Измерить по линейке», приблизьте линейку и отметьте её концы."),
                line(good(b), "Масштаб второго среза верен.", "Второй срез снят при том же увеличении: впишите ему тот же масштаб в сведениях о срезе."),
                line(b["quarter_turns"] == 2 and a["quarter_turns"] == 0, "Перевёрнутый срез поставлен верно.", "Один из срезов лежит вверх ногами: дорсальная сторона внизу. Задайте ему поворот 180°, а другой не поворачивайте.")]


@lesson("m3_contour", "{result}")
class Contour:
    @staticmethod
    def prepare(c: Copy) -> dict:
        p = c.project("Кошка 3", animal="3", um_per_px=4)
        s = c.section("cat3-1", p, "Срез с пятном", stain="myelin", um_per_px=4)
        ids = c.compute(s, candidates=2)
        c.wait(ids, "Считаю учебный срез")
        return links(project=p, section=s["id"], result=ids[-1])

    @staticmethod
    def check(c: Copy) -> list[dict]:
        s = c.find("cat3-1")
        g = c.get(f"/sections/{s['id']}/gray") if s else None
        if not g:
            return [line(False, "", "Сохранённого контура пока нет. Откройте «Исправить» → «Открыть и поправить», поправьте контур и сохраните.")]
        mine, want = Polygon(g["xy"]).buffer(0), shape(c.truth("cat3-1")["gray_matter"]).buffer(0)
        q = mine.intersection(want).area / mine.union(want).area
        j = c.last(s)
        used = j and j["params"].get("gray") and j["result"]
        return [line(q > 0.88, f"Контур совпадает с настоящим на {q:.0%}.", f"Контур совпадает с настоящим на {q:.0%}, нужно хотя бы 88 %. Серое вещество продолжается под пятном: ведите контур так, как он шёл бы без пятна."),
                line(used, "Карта пересчитана с вашим контуром.", "Контур сохранён, но карта ещё прежняя: вернитесь к карте и нажмите «Пересчитать»."),
                line(used and near(j["result"]["level"], "C6"), "Сегмент теперь верный: C6.", "Сегмент пока неверный. Проверьте, что контур симметричен и не заходит в белое вещество.")]


@lesson("m4_level", "{project}")
class Level:
    @staticmethod
    def prepare(c: Copy) -> dict:
        p = c.project("Кошка 4", animal="4", um_per_px=4)
        a, b = c.section("cat4-1", p, "Срез А", stain="myelin", um_per_px=4), c.section("cat4-2", p, "Срез Б", stain="myelin", um_per_px=4, note="По протоколу взят из L2–L3.")
        x, y = c.compute(a), c.compute(b)
        c.wait([*x, *y], "Считаю учебные срезы")
        return links(project=p, section1=a["id"], section2=b["id"], result1=x[-1], result2=y[-1])

    @staticmethod
    def check(c: Copy) -> list[dict]:
        a, b = c.find("cat4-1"), c.find("cat4-2")
        x, y = (c.get(f"/sections/{s['id']}")["conclusion"] if s else None for s in (a, b))
        j = c.last(b)
        limit = (j or {}).get("result", {}).get("limit")
        inside = limit and all(near(v, "L2", 2) for v in limit)
        return [line(x, "По срезу А есть заключение.", "Срез А: откройте его карту и примите её."),
                line(x and near(x["level"], "L5"), "Сегмент среза А верный.", "Срез А: принятый сегмент далёк от настоящего. Программа в нём уверена, и не зря."),
                line(inside, f"Срез Б пересчитан с известным сегментом: {'–'.join(limit) if limit else ''}.", "Срез Б: программа не уверена. В примечании к срезу сказано, что известно из протокола. Задайте этот сегмент в «Исправить» и пересчитайте."),
                line(y and inside and near(y["level"], "L2", 1), "Сегмент среза Б принят.", "Срез Б: примите пересчитанную карту.")]


@lesson("m5_map", "{result}")
class Map:
    @staticmethod
    def prepare(c: Copy) -> dict:
        p = c.project("Кошка 5", animal="5", um_per_px=4)
        s = c.section("cat5-1", p, "Срез между двумя уровнями", stain="myelin", um_per_px=4)
        ids = c.compute(s, candidates=3)
        c.wait(ids, "Считаю учебный срез")
        return links(project=p, section=s["id"], result=ids[-1])

    @staticmethod
    def check(c: Copy) -> list[dict]:
        all_ = c.maps(c.find("cat5-1"))
        mine = [j for j in all_ if j["params"].get("position")]
        first = ((c.get(f"/jobs/{all_[-1]['id']}/map") or {}).get("candidates") or [{}]) if all_ else [{}]
        seen = c.seen()
        compared = any(performed(seen, f"/compare/{a}/{b}") for j in mine for a, b in
                       ((all_[-1]["id"], j["id"]), (j["id"], all_[-1]["id"])) if a != b)
        return [line(mine, "Есть карта по варианту, который выбрали вы.", "Постройте карту по второму варианту: «Исправить» → «По какой позиции атласа строить карту»."),
                line(any(j["params"]["position"] != first[0].get("id") for j in mine), "Это не тот вариант, который программа поставила первым.", "Выберите не первый вариант, а другой: иначе сравнивать нечего.") if mine else line(False, "", "Сравнивать пока нечего."),
                line(compared, "Карты сравнены.", "Сравните выбранную карту с исходной через список «Сравнить с…» над картой.")]


@lesson("m6_modes", "{result}")
class Modes:
    @staticmethod
    def prepare(c: Copy) -> dict:
        p = c.project("Кошка 6", animal="6", um_per_px=4)
        s = c.section("cat6-1", p, "Срез с видимой границей", stain="myelin", um_per_px=4)
        ids = c.compute(s, candidates=2)
        c.wait(ids, "Считаю учебный срез")
        return links(project=p, section=s["id"], result=ids[-1])

    @staticmethod
    def check(c: Copy) -> list[dict]:
        s = c.find("cat6-1")
        jobs = [j for j in c.jobs(s) if j["state"] == "done"]
        a = [j for j in jobs if j["type"] == "section.myelin" and j["extra"].get("after")]
        b = [j for j in jobs if j["type"] == "section.borders" and not j["extra"].get("repeat_of")]
        far = None
        if b:
            fs = (c.get(f"/jobs/{b[0]['id']}/files/contours.geojson") or {}).get("features", [])
            mine = [LineString(f["geometry"]["coordinates"]) for f in fs if f["properties"]["name"] == "border" and f["properties"]["origin"] == "manual"]
            if mine:
                far = float(np.mean([min(q.distance(Point(p)) for q in mine) for p in c.truth("cat6-1")["seam"][3:-3]]))
        again = next((j for j in jobs if j["extra"].get("repeat_of")), None)
        same = again and (c.get(f"/jobs/{again['id']}/inputs") or {}).get("repeat")
        return [line(a, "Способ первый: входы исправлены, карта пересчитана программой.", "Способ первый: в «Исправить» выберите другой вариант, сегмент или контур и пересчитайте."),
                line(b, "Способ второй: граница передвинута на срезе.", "Способ второй: «Исправить» → «Двигать границы на срезе»."),
                line(far is not None and far < 6, "Граница V–VI слева лежит на видимой линии.", "Граница V–VI слева пока не на видимой линии" + (f": среднее расстояние {far:.0f} пикселей, нужно меньше 6." if far is not None else ".") + " Добавьте точек щелчками по линии и подвиньте каждую."),
                line(same and same["numbers"], "Повтор дал тот же результат.", "Нажмите «Повторить» на странице карты и дождитесь ответа.")]


@lesson("m7_neurons", "{result}")
class Neurons:
    @staticmethod
    def prepare(c: Copy) -> dict:
        p = c.project("Кошка 7", animal="7", stain="neun", um_per_px=2)
        s = c.section("cat7-1", p, "Срез NeuN", stain="neun", um_per_px=2)
        ids = c.compute(s, "neurons", cells={"cellpose_size": 45}, candidates=2)
        c.wait(ids, "Ищу нейроны на учебном срезе")
        return links(project=p, section=s["id"], result=(c.last(s) or {"id": ids[-1]})["id"])

    @staticmethod
    def check(c: Copy) -> list[dict]:
        s, t = c.find("cat7-1"), c.truth("cat7-1")
        jobs = [j for j in c.jobs(s) if j["state"] == "done"]
        size = [j["params"]["cellpose_size"] for j in jobs if j["type"] == "cells.segment"]
        good = any(abs(np.log(v / RIGHT_PX)) <= 0.41 for v in size)
        d = c.get(f"/sections/{s['id']}/points") if s else None
        p = np.array([[q["x"], q["y"]] for q in (d or {}).get("points", []) if q["sure"]], float).reshape(-1, 2)
        by = lambda q, r: len(p) > 0 and bool((np.hypot(p[:, 0] - q[0], p[:, 1] - q[1]) < r).any())
        added = sum(by((q["x"], q["y"]), 1.3 * q["r_um"] / t["um_per_px"] + 2) for q in missed(t))
        left = sum(by(q, 12) for q in t["specks"])
        last = c.last(s)
        return [line(good, "Диаметр клетки подобран верно.", f"Поиск был с диаметром {', '.join(f'{v:g}' for v in dict.fromkeys(size)) or '—'}: это не похоже на размер клеток. Измерьте линейкой несколько клеток средней величины."),
                line(added == 5, "Все пять пропущенных крупных нейронов отмечены.", f"Пропущенные крупные нейроны: отмечено {added} из 5. Они в пластине IX справа, программа их не нашла."),
                line(d and not left, "Соринки из разметки убраны.", f"Осталось соринок, принятых за нейроны: {left if d else len(t['specks'])}. У них угловатая форма, и они темнее клеток."),
                line(last and last["params"].get("points"), "Таблица пересчитана по вашей разметке.", "Пересчитайте карту, выбрав в «Исправить» → «Нейроны» свою разметку.")]


@lesson("m8_conclusion", "{result}")
class Conclude:
    @staticmethod
    def prepare(c: Copy) -> dict:
        p = c.project("Кошка 8", animal="8", age_group="adult", um_per_px=4)
        s = c.section("cat8-1b", p, "Срез для статьи", stain="myelin", um_per_px=4)
        ids = c.compute(s, candidates=2)
        c.wait(ids, "Считаю учебный срез")
        return links(project=p, section=s["id"], result=ids[-1], summary=p)

    @staticmethod
    def check(c: Copy) -> list[dict]:
        s, seen = c.find("cat8-1b") or c.find("cat8-1"), c.seen()
        e = c.get(f"/sections/{s['id']}")["conclusion"] if s else None
        return [line(e, "Карта принята.", "Примите карту: блок «Заключение» под картой."),
                line(e and near(e["level"], "L6"), "Сегмент в заключении верный.", "Сегмент в заключении далёк от настоящего."),
                line(e and performed(seen, f"/jobs/{e['job']}/figure.svg", save="png"), "Рисунок PNG запрошен для принятой карты.", "Сохраните рисунок принятой карты через «Рисунок для статьи» → «Сохранить PNG»."),
                line(s and performed(seen, f"/projects/{s['project']}/summary.csv"), "Таблица скачана.", "Скачайте таблицу в разделе «Итоги» этого проекта.")]


@lesson("m9_series", "{series}")
class Series:
    ORDER = tuple(samples.SERIES)
    WRONG = "cat9-4"

    @staticmethod
    def prepare(c: Copy) -> dict:
        p = c.project("Кошка 9", animal="9", um_per_px=4)
        rows = [(n, c.section(n, p, f"стекло {k}", stain="myelin", um_per_px=4)) for n, k in zip(Series.ORDER, (12, 14, 21, 23, 25, 27, 41, 43))]
        ids = []
        for n, s in rows:
            # В учебном протоколе стекла 23 указан отдел, у остальных известен точный сегмент.
            low, high = ("T1", "T13") if n == Series.WRONG else (c.truth(n)["segment"],) * 2
            ids.extend(c.compute(s, candidates=1, level_from=low, level_to=high))
        c.wait(ids, "Считаю срезы серии")
        for n, s in rows:
            if n != Series.WRONG:
                c.accept(s, c.truth(n)["segment"])
        return links(project=p, series=p, summary=p)

    @staticmethod
    def check(c: Copy) -> list[dict]:
        s = c.find(Series.WRONG)
        r = c.get(f"/projects/{s['project']}/series") if s else None
        now = [q["section"] for q in (r or {}).get("rows", [])]
        want = [(c.find(n) or {}).get("id") for n in Series.ORDER]
        j, e = c.last(s), c.get(f"/sections/{s['id']}")["conclusion"] if s else None
        fixed = j and j["result"].get("limit") == [j["result"]["level"]] * 2 and near(j["result"]["level"], "T3", 1)
        return [line(len(now) == 8, "Все восемь срезов в серии.", f"В серии {len(now)} срезов из 8."),
                line(now == want, "Порядок верный: от головы к хвосту.", "Порядок пока неверный. Номера стёкол растут от головы к хвосту."),
                line(fixed, "Срез со стекла 23 пересчитан с сегментом из серии.", "Стекло 23: ответ по одному срезу не согласуется с соседями. Нажмите у него «Пересчитать как…»."),
                line(fixed and e and near(e["level"], "T3", 1) and e["job"] == j["id"], "Новая карта принята.", "Откройте новую карту стекла 23 и примите её."),
                line(s and performed(c.seen(), f"/projects/{s['project']}/summary.csv"), "Сводная таблица скачана.", "Скачайте таблицу в разделе «Итоги» проекта серии.")]


@lesson("m10_animals", "/projects")
class Animals:
    NAMES = ("Кошка 10", "Кошка 11", "Кошка 12", "Кошка 13")

    @staticmethod
    def prepare(c: Copy) -> dict:
        ids, todo, out = [], [], {}
        for n, name in enumerate(Animals.NAMES):
            p = c.project(name, animal=str(10 + n), group=("контроль", "контроль", "опыт", "")[n], stain="neun", um_per_px=4)
            out[f"project{n + 1}"] = f"/projects/{p}"
            for k, lev in ((1, "L5"), (2, "L6")):
                f = f"cat{10 + n}-{k}"
                s = c.section(f, p, f"срез {k}", stain="neun", um_per_px=4)
                if not s["has_points"]:
                    c.send("PUT", f"/sections/{s['id']}/points", {"points": [{"x": q["x"], "y": q["y"]} for q in c.truth(f)["neurons"]], "base": 0})
                ids += c.compute(s, "neurons-from-points", candidates=1, level_from=lev, level_to=lev)
                todo.append((s, lev))
            c.say(f"Рисую срезы: животных {n + 1} из {len(Animals.NAMES)}")
        c.wait(ids, "Считаю срезы четырёх животных")
        for s, lev in todo:
            c.accept(s, lev)
        return out

    @staticmethod
    def check(c: Copy) -> list[dict]:
        p = next((q for q in c.get("/projects") or [] if q["name"] == "Кошка 13"), {})
        asked = c.seen()
        return [line(p.get("group", "").strip().lower() == "опыт", "Кошка 13 в группе «опыт».", "У кошки 13 не указана группа. Откройте её проект, «Изменить сведения», и впишите: опыт."),
                line(performed(asked, "/animals", metric="density"), "Вы смотрели плотность нейронов.", "Откройте «Сравнение животных» и выберите показатель «Плотность нейронов»."),
                line(performed(asked, "/animals", metric="density", level_from="L5", level_to="L6"), "Сравнение ограничено сегментами L5 и L6.", "Укажите диапазон от L5 до L6.")]


@lesson("m11_trust", "{control}")
class Trust:
    @staticmethod
    def prepare(c: Copy) -> dict:
        p = c.project("Кошка 14", animal="14", stain="neun", um_per_px=2)
        s = c.section("cat14-1", p, "Срез NeuN для проверки", stain="neun", um_per_px=2)
        ids = c.compute(s, "neurons", cells={"cellpose_size": 12}, candidates=2)
        c.wait(ids, "Ищу нейроны на учебном срезе")
        return {**links(project=p, section=s["id"]), "control": f"/sections/{s['id']}/control"}

    @staticmethod
    def check(c: Copy) -> list[dict]:
        s, t = c.find("cat14-1"), c.truth("cat14-1")
        d = c.get(f"/sections/{s['id']}/control") if s else None
        if not d or not d.get("areas"):
            return [line(False, "", "Размеченного участка пока нет: выделите прямоугольник инструментом «Участок» и сохраните.")]
        within = lambda q: any(a["x"] <= q["x"] < a["x"] + a["width"] and a["y"] <= q["y"] < a["y"] + a["height"] for a in d["areas"])
        real, mine = [q for q in t["neurons"] if within(q)], [q for q in d["points"] if within(q) and q["sure"]]
        a, b = (np.array([[q["x"], q["y"]] for q in rows], float).reshape(-1, 2) for rows in (real, mine))
        gap = np.linalg.norm(a[:, None] - b[None], axis=2) if len(a) and len(b) else np.full((len(a), len(b)), 99.0)
        hit = sum((gap.min(1) < 12)) if gap.size else 0
        wrong = sum((gap.min(0) >= 14)) if gap.size else len(b)
        return [line(len(real) >= 15, f"На участке {len(real)} нейронов.", f"На участке только {len(real)} нейронов, нужно хотя бы 15. Выделите участок побольше или в другом месте."),
                line(len(real) and hit >= 0.85 * len(real), f"Отмечено {hit} из {len(real)}.", f"Отмечено {hit} из {len(real)} нейронов участка. Оценка честная, только если на участке отмечены все."),
                line(wrong <= max(1, 0.12 * len(b)), "Лишних точек почти нет.", f"Точек не на нейронах: {wrong}. Ставьте точку в центр тела клетки."),
                line(performed(c.seen(), f"/sections/{s['id']}/score"), "Оценка посчитана.", "Сохраните разметку: оценка появится справа.")]


@lesson("m12_atlas", "{result}")
class Atlas:
    @staticmethod
    def prepare(c: Copy) -> dict:
        p = c.project("Кошка 15", animal="15", um_per_px=4)
        s = c.section("cat15-1", p, "Срез и атлас", stain="myelin", um_per_px=4)
        ids = c.compute(s, candidates=1)
        c.wait(ids, "Считаю учебный срез")
        at = (c.get(f"/jobs/{ids[-1]}/map") or {}).get("candidates", [{"id": "L4_M"}])[0]["id"]
        return {**links(project=p, section=s["id"], result=ids[-1]), "atlas": f"/atlas/{at}"}

    @staticmethod
    def check(c: Copy) -> list[dict]:
        seen = c.seen()
        maps = c.maps(c.find("cat15-1"))
        original = (c.get(f"/jobs/{maps[-1]['id']}/map") or {}) if maps else {}
        position = (original.get("candidates") or [{}])[0].get("id")
        edited = any(r["id"] == position and r["edited"] for r in c.get("/atlas") or [])
        with_edits = any(position in (c.get(f"/jobs/{j['id']}/files/inputs/atlas.json") or {}) for j in maps[:-1])
        return [line(position and performed(seen, f"/atlas/{position}", "PUT"), "Правка атласа сохранена.", "Сдвиньте любую границу позиции и нажмите «Сохранить черновик»."),
                line(with_edits, "Срез пересчитан с правкой атласа.", "Вернитесь к карте: на ней появилась пометка «Карта устарела». Пересчитайте срез."),
                line(position and performed(seen, f"/atlas/{position}", "DELETE") and not edited, "Встроенная обводка возвращена.", "Верните встроенную обводку: кнопка внизу панели редактора атласа" + (f", позиция {position.replace('_', ' ')}." if position else "."))]


@lesson("m13_team", "/jobs")
class Team:
    @staticmethod
    def prepare(c: Copy) -> dict:
        p = c.project("Кошка 16", animal="16", um_per_px=4)
        s = c.section("cat16-1", p, "Упавший расчёт", stain="myelin", um_per_px=4)
        ids = c.compute(s, candidates=1)
        c.wait(ids, "Готовлю расчёт с ошибкой", may_fail=True)
        return links(project=p, section=s["id"])

    @staticmethod
    def check(c: Copy) -> list[dict]:
        s = c.find("cat16-1")
        a = c.get("/access") or {}
        j = c.last(s)
        return [line(a.get("open"), "Доступ из сети открыт.", "Откройте «Управление» → «Доступ из сети» и включите доступ для других компьютеров."),
                line(s and s["quarter_turns"] == 1, "Причина сбоя устранена: срез поставлен верно.", "Найдите в очереди расчёт с ошибкой и прочитайте причину: в ней сказано, что сделать со снимком."),
                line(j and s and s["quarter_turns"] == 1 and near(j["result"]["level"], "L4"), "Расчёт прошёл.", "Запустите расчёт среза ещё раз после исправления.")]


@lesson("m14_final", "/projects", ("final-1", "final-2", "final-3b"))
class Final:
    WANT = {"final-1": "C8", "final-2": "L5", "final-3b": "L4"}

    @staticmethod
    def prepare(c: Copy) -> dict:
        for n in Final.WANT:
            samples.sample(c.root, f"{n}.png")
        return {}

    @staticmethod
    def check(c: Copy) -> list[dict]:
        rows = {n: c.find(n) for n in Final.WANT}
        have = [s for s in rows.values() if s]
        out = [line(len(have) == 3, "Все три среза загружены.", f"Загружено срезов: {len(have)} из 3."),
               line(have and len({s["project"] for s in have}) == 1, "Срезы в одном проекте.", "Все три среза — от одного животного: им место в одном проекте.")]
        for k, (n, want) in enumerate(Final.WANT.items(), 1):
            e = c.get(f"/sections/{rows[n]['id']}")["conclusion"] if rows[n] else None
            out.append(line(e and near(e["level"], want), f"Срез {k}: принятый сегмент верен.", f"Срез {k}: " + ("заключения пока нет." if not e else "принятый сегмент далёк от настоящего. Проверьте поворот и контур.")))
        same = len(have) == 3 and len({s["project"] for s in have}) == 1
        out.append(line(same and performed(c.seen(), f"/projects/{have[0]['project']}/summary.csv"), "Сводка скачана.", "Скачайте таблицу из «Итогов» проекта с тремя срезами."))
        return out
