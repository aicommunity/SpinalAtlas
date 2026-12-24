"""Задания «сделать в системе» и урок с консолью на настоящей работающей системе."""
import json

import httpx
import pytest

from spinalatlas.learn import samples
from tests.learn.solutions import FILES
from tests.learn.test_course import edit, run
from tests.system import test_up
from tests.system.test_worker import wait

system = test_up.system


@pytest.fixture(scope="module")
def api(system):
    c = httpx.Client(base_url=system["url"], timeout=300)
    yield c
    c.close()


def check(api, uid):
    return api.post(f"/api/v1/learn/units/{uid}/check").json()


def add(api, sample, **meta):
    b = api.get(f"/api/v1/learn/samples/{sample}").content
    return api.post("/api/v1/sections", files={"file": (sample, b)}, data={"meta": json.dumps(meta)}).json()


def test_lessons_follow_real_work(system, api, tmp_path):
    assert check(api, "w1_system")["passed"]
    assert not check(api, "w2_upload")["passed"]
    s = add(api, "training-myelin.png", name="Учебный", stain="neun", segment="L4")
    r = check(api, "w2_upload")
    assert [x["ok"] for x in r["lines"]] == [True, False, False, False]  # каждая ошибка названа отдельно
    api.put(f"/api/v1/sections/{s['id']}", json={"name": "Учебный", "stain": "myelin", "um_per_px": 4})
    assert check(api, "w2_upload")["passed"]
    assert not check(api, "w3_queue")["passed"]
    for level in (0.7, 0.95):
        j = api.post(f"/api/v1/sections/{s['id']}/process", json={"pipeline": "myelin", "params": {"min_agreement": level}}).json()[0]
        assert wait(lambda j=j: (d := api.get(f"/api/v1/jobs/{j['id']}").json())["state"] in ("done", "failed") and d, 60)["state"] == "done"
        assert check(api, "w3_queue")["passed"] and check(api, "w5_map")["passed"] == (level == 0.95)


def test_atlas_and_points(system, api):
    assert not check(api, "w6_atlas")["passed"]
    e = api.get("/api/v1/atlas/S1_R").json()
    api.put("/api/v1/atlas/S1_R", json={k: e[k] for k in ("lines", "virtual", "labels", "revision")})
    assert check(api, "w6_atlas")["passed"]
    api.delete("/api/v1/atlas/S1_R")
    s = add(api, "training-neun.png", name="Клетки", stain="neun")
    truth = samples.truth(system["ws"].parent / "learn", "training-neun.png")["neurons"]
    big = [q for q in truth if q["r_um"] > 14][:20]
    url = f"/api/v1/sections/{s['id']}/points"
    api.put(url, json={"points": [{"x": q["x"] + 60, "y": q["y"] + 60} for q in big]})
    assert not check(api, "w7_neurons")["passed"]
    api.put(url, json={"points": [{"x": q["x"] + 1, "y": q["y"]} for q in big], "base": 1})
    assert check(api, "w7_neurons")["passed"], check(api, "w7_neurons")
    api.put(url, json={"points": [{"x": q["x"], "y": q["y"]} for q in big + big[:1]], "base": 2})
    assert not check(api, "w7_neurons")["passed"]  # две точки на одной клетке


def test_console_lesson(api):
    s = run(api, "p1_console")
    assert s["code"] != 0 and "допишите шаг 1" in s["text"]
    edit(api, "p1_console", *FILES["p1_console"])
    s = run(api, "p1_console")
    assert s["code"] == 0, s["text"]
    r = check(api, "p1_console")
    assert r["passed"], r["lines"]
