"""Учебная копия: запуск по требованию, у каждого своя, наружу не открывается, останавливается сама."""
import re
from types import SimpleNamespace

import numpy as np
import pytest
from fastapi.responses import StreamingResponse
from fastapi.testclient import TestClient

from spinalatlas.client.app import create_app as client_app
from spinalatlas.core import io
from spinalatlas.core.paths import init_workspace
from spinalatlas.learn import catalog, demo_nets, samples
from spinalatlas.learn.lessons import LESSONS, Animals, Atlas, Copy, Final, First, Map, Series
from spinalatlas.server.app import create_app
from spinalatlas.service.settings import Settings
from tests.system.test_worker import wait

L, T = "/api/v1/learn", "/training/api/v1"


def begin(c, uid, t=100):
    assert c.post(f"{L}/units/{uid}/begin").status_code == 202
    s = wait(lambda: (q := c.get(f"{L}/training").json())["state"] in ("ready", "failed") and q, t)
    assert s["state"] == "ready", s
    return s


@pytest.fixture
def client(tmp_path, monkeypatch):
    """Клиент без единого сервера: курс всё равно должен идти."""
    monkeypatch.setenv("SPINALATLAS_LEARN", str(tmp_path / "Учёба"))
    monkeypatch.setenv("SPINALATLAS_CONFIG", str(tmp_path / "config"))
    with TestClient(client_app()) as c:
        yield c


def test_lesson_runs_without_any_server(client):
    c = client
    assert c.get("/api/v1/projects").status_code == 409 and c.get(f"{T}/projects").status_code == 410
    s = begin(c, "m2_pictures")
    assert s["files"] == ["cat2-1.png", "cat2-2.png"] and s["start"].startswith("/projects/") and s["alive"]
    assert c.get(f"{T}/health").json()["training"]
    assert [p["name"] for p in c.get(f"{T}/projects").json()] == ["Кошка 2"]
    r = c.post(f"{L}/units/m2_pictures/check").json()
    assert not r["passed"] and "0 из 2" in r["lines"][0]["text"]
    pid = s["start"].split("/")[-1]
    for n, turns in (("cat2-1", 0), ("cat2-2", 2)):
        b = c.get(f"{L}/samples/{n}.png").content
        a = c.post(f"{T}/sections", files={"file": (f"{n}.png", b)}, data={"meta": f'{{"name": "{n}", "project": "{pid}", "stain": "myelin", "um_per_px": 5.05, "quarter_turns": {turns}}}'})
        assert a.status_code == 201, a.text
    assert c.post(f"{L}/units/m2_pictures/check").json()["passed"]
    assert c.get(f"{T}/learn").status_code == 404  # курс внутри копии не открывается
    begin(c, "m2_pictures", 5)  # второй раз материалы не готовятся и сделанное не трогают
    assert len(c.get(f"{T}/sections").json()) == 2
    # доступ из сети только изображается
    assert c.put(f"{T}/access", json={"open": True, "name": "хозяин", "password": "учебный пароль"}).status_code == 202
    d = c.get(f"{T}/access").json()
    assert d["open"] and d["training"] and c.get(f"{T}/health").json()["auth_required"] is False
    # начать заново: проектов нет, зачёт остаётся
    assert c.post(f"{L}/training/reset").status_code == 204
    assert c.get(f"{L}/units/m2_pictures").json()["task_done"] and not c.get(f"{L}/training").json()["alive"]


def test_download_credit_stays_with_its_lesson_and_project(client, monkeypatch):
    """Запросы проходят настоящие учебные маршруты. Ответы копии заменены коротким потоком."""
    lab = client.app.state.sandboxes
    c = lab.copy("локально")
    init_workspace(c.ws)
    c.url = "http://127.0.0.1:1"
    monkeypatch.setattr(type(c), "alive", property(lambda self: True))
    monkeypatch.setattr(Copy, "find", lambda self, sample: {"id": "cut", "project": "p8"})
    monkeypatch.setattr(Copy, "get", lambda self, path: {"conclusion": {"job": "map8", "level": "L6"}})
    status = 200

    async def proxy(*_):
        return StreamingResponse(iter([b"body"]), status_code=status)

    monkeypatch.setattr("spinalatlas.learn.routes.relay", proxy)

    def check():
        return [r["ok"] for r in client.post(f"{L}/units/m8_conclusion/check").json()["lines"]][-2:]

    table, png = f"{T}/projects/p8/summary.csv", f"{T}/jobs/map8/figure.svg?save=png"
    c.stage = {"state": "ready", "unit": "m9_series"}
    assert client.get(table).is_success and client.get(png).is_success
    c.stage = {"state": "ready", "unit": "m8_conclusion"}
    assert check() == [False, False]  # совпали даже адреса, но это был другой урок
    status = 404
    assert client.get(table).status_code == client.get(png).status_code == 404
    assert check() == [False, False]
    status = 200
    for path in ("/projects/p9/summary.csv", "/jobs/map8/figure.svg?save=svg", "/jobs/map9/figure.svg?save=png"):
        assert client.get(T + path).is_success
    assert check() == [False, False]
    assert client.get(png).is_success and check() == [True, False]
    assert client.get(table).is_success and check() == [True, True]
    lab.reset("локально")
    init_workspace(c.ws)
    assert check() == [False, False]


def test_lesson_actions_require_correct_objects():
    events = ["GET /projects/foreign/summary.csv", "GET /compare/other/another"]
    c = SimpleNamespace(seen=lambda: events,
                        find=lambda name: {"id": name, "project": "mine"},
                        get=lambda _: {"conclusion": None, "rows": [], "candidates": [{"id": "first"}]},
                        last=lambda _: None, maps=lambda _: [{"id": "new", "params": {"position": "second"}}, {"id": "old", "params": {}}])
    assert not any(test.check(c)[-1]["ok"] for test in (Series, Final, Map))
    events += ["GET /projects/mine/summary.csv", "GET /compare/old/new"]
    assert all(test.check(c)[-1]["ok"] for test in (Series, Final, Map))


def test_first_lesson_requires_adult_project():
    s = {"id": "test", "name": "Кошка", "stain": "myelin", "um_per_px": 4, "age_group": "unknown"}
    job = {"id": "ok", "result": {"refused": False}}
    inputs = {"stale": [], "recorded": {"schema": 3}}
    paths = {"/sections/test": s, "/jobs/ok/inputs": inputs, "/jobs/ok/map": {"regions": [{"name": "VII"}]}}
    c = SimpleNamespace(find=lambda _: s, get=paths.get, last=lambda _: job)
    assert not all(q["ok"] for q in First.check(c))
    s["age_group"] = "adult"
    assert all(q["ok"] for q in First.check(c))
    job["result"]["refused"] = True
    assert not First.check(c)[-1]["ok"]
    job["result"]["refused"] = False
    inputs["stale"] = [{"what": "species"}]
    assert not First.check(c)[-1]["ok"]
    inputs["stale"] = []
    paths["/jobs/ok/map"] = {"regions": []}
    assert not First.check(c)[-1]["ok"]


def test_exercises_use_the_assigned_atlas_position_and_range():
    events = ["PUT /atlas/C3_M", "DELETE /atlas/C3_M", "GET /animals?metric=density&level_from=L5&level_to=S1"]

    def get(path):
        if path.endswith("/map"):
            return {"candidates": [{"id": "L4_M"}]}
        if path.endswith("/atlas.json"):
            return {position: {"features": []}}
        return []

    c = SimpleNamespace(seen=lambda: events, get=get, maps=lambda _: [{"id": "new"}, {"id": "original"}], find=lambda _: {})
    position = "C3_M"
    assert not any(r["ok"] for r in Atlas.check(c))
    assert not Animals.check(c)[-1]["ok"]
    events += ["PUT /atlas/L4_M", "DELETE /atlas/L4_M", "GET /animals?level_to=L6&metric=density&level_from=L5"]
    position = "L4_M"
    assert all(r["ok"] for r in Atlas.check(c))
    assert Animals.check(c)[-1]["ok"]


def test_two_learners_on_one_server(tmp_path):
    app = create_app(init_workspace(tmp_path / "ws"), Settings(host="0.0.0.0", orchestrator_port=1))
    for name in ("Анна", "Борис"):
        app.state.accounts.create(name, "верный пароль", "observer", must_change=False)  # прав исследователя для курса не нужно
    with TestClient(app) as c:
        assert c.get(f"{T}/projects").status_code == 401 and c.post(f"{L}/units/m1_first/begin").status_code == 401
        both = {}
        for name in ("Анна", "Борис"):
            c.cookies.clear()
            c.post("/api/v1/auth/login", json={"name": name, "password": "верный пароль"})
            begin(c, "m1_first")
            both[name] = dict(c.cookies)
        c.cookies.clear()
        c.cookies.update(both["Анна"])
        meta = {"name": "Проект Анны", "species": "кошка", "age_group": "adult"}
        assert c.post(f"{T}/projects", json=meta).status_code == 201
        p = c.get(f"{T}/projects").json()[0]["id"]
        b = c.get(f"{L}/samples/cat1-1.png").content
        s = c.post(f"{T}/sections", files={"file": ("cat1-1.png", b)}, data={"meta": f'{{"name": "мой", "project": "{p}", "stain": "myelin", "um_per_px": 4}}'}).json()
        j = c.post(f"{T}/sections/{s['id']}/process", json={"pipeline": "myelin", "params": {"candidates": 1}}).json()[0]["id"]
        wait(lambda: c.get(f"{T}/jobs/{j}").json()["state"] == "done", 60)
        result = c.post(f"{L}/units/m1_first/check").json()
        assert result["passed"], result
        c.cookies.clear()
        c.cookies.update(both["Борис"])
        assert c.get(f"{T}/projects").json() == [] and not c.post(f"{L}/units/m1_first/check").json()["passed"]  # чужая работа зачётом не становится
        c.app.state.sandboxes.idle_s = 0  # следующий обход — не позже чем через 20 секунд
        wait(lambda: not any(q.alive for q in c.app.state.sandboxes._copies.values()), 60)  # простаивающие остановились сами
        assert c.get(f"{T}/projects").status_code == 410


def test_copies_started_at_the_same_moment_do_not_collide(tmp_path):
    from concurrent.futures import ThreadPoolExecutor

    from spinalatlas.learn.sandbox import Sandboxes
    s = Sandboxes(tmp_path)
    try:
        with ThreadPoolExecutor(4) as p:
            made = list(p.map(s.ensure, ("а", "б", "в", "г")))
        assert len({c.url for c in made}) == 4 and all(c.alive for c in made)
    finally:
        s.close()
    assert not any(c.alive for c in made)


def test_every_lesson_has_materials_and_truth():
    units = {k: u for k, u in catalog.load()["units"].items() if u["kind"] == "training"}
    assert set(units) == set(LESSONS) and len(units) == 14
    assert 120 <= sum(u["minutes"] for u in units.values()) <= 180
    for uid, u in units.items():
        assert set(LESSONS[uid].files) <= set(samples.SCENES), uid
        assert re.findall(r"\]\(app:", u["text"]) or uid == "m14_final", uid


def test_demo_search_depends_on_the_diameter(tmp_path):
    t = samples.truth(tmp_path, "cat7-1.png")
    real = np.array([[q["x"], q["y"]] for q in t["neurons"]])
    share = {}
    for size in (12, 45):
        xy, _ = demo_nets.find(t, size)
        share[size] = (np.linalg.norm(real[:, None] - xy[None], axis=2).min(1) < 3).mean()
    assert share[12] > 0.95 and share[45] < 0.75
    lost = demo_nets.missed(t)
    xy, _ = demo_nets.find(t, 12)
    assert len(lost) == 5 and all(np.hypot(*(xy - [q["x"], q["y"]]).T).min() > 5 for q in lost) and len(t["specks"]) == 4
    out = tmp_path / "out"
    out.mkdir()
    r = demo_nets.write(samples.sample(tmp_path, "cat7-1.png"), t, 12, out)
    z = np.load(out / "cells.npz")
    assert z["labels"].max() == r["cells"] == len(z["source"]) and (out / "cells.csv").read_text(encoding="utf-8-sig").count("\n") == r["cells"] + 1


def test_difficulties_are_where_the_lessons_say(tmp_path):
    a, b = (samples.truth(tmp_path, f"cat2-{n}.png") for n in (1, 2))
    img = io.imread(samples.sample(tmp_path, "cat2-1.png"))
    (x0, y), (x1, _) = a["bar"]["ends"]
    assert (img[y, x0 + 2:x1 - 2] < 60).all() and x1 - x0 == a["bar"]["um"] / a["um_per_px"] and b["lying"] == 2
    thin, full = (sum(q["region"] in ("VIII", "IX") for q in samples.truth(tmp_path, f"cat{n}-1.png")["neurons"]) for n in (12, 10))
    assert thin < 0.75 * full
    assert len(samples.truth(tmp_path, "cat6-1.png")["seam"]) > 25


def test_series_never_reuses_another_animals_slide(tmp_path):
    # Ранее восьмой снимок серии и срез А урока 4 были одинаковыми, в общей копии в серию попадало семь срезов.
    own = [scene for name, scene in samples.SCENES.items() if not name.startswith("training-")]
    assert io.sha256(samples.sample(tmp_path, f"{Series.ORDER[-1]}.png")) != io.sha256(samples.sample(tmp_path, "cat4-1.png"))
    assert len(own) == len(set(own))


def test_help_covers_the_program(client):
    rows = client.get("/api/v1/help").json()
    assert len(rows) >= 15 and all(len(a["text"]) > 200 and a["title"] for a in rows) and len({a["id"] for a in rows}) == len(rows)


