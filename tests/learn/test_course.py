import json
import time

import pytest
from fastapi.testclient import TestClient

from spinalatlas.core.paths import init_workspace
from spinalatlas.learn import catalog
from spinalatlas.learn.progress import Progress
from spinalatlas.server.app import create_app
from spinalatlas.service.settings import Settings
from tests.learn.solutions import FILES


@pytest.fixture
def api(tmp_path, monkeypatch):
    monkeypatch.setenv("SPINALATLAS_LEARN", str(tmp_path / "Учёба"))
    with TestClient(create_app(init_workspace(tmp_path / "ws"), Settings(orchestrator_port=1))) as c:
        yield c


def right(unit):
    return {q["id"]: next(o["id"] for o in q["options"] if o.get("right")) for q in unit["quiz"]}


def test_course_is_complete():
    c = catalog.load()
    assert len(c["units"]) == 24 and list(catalog.TRACKS)[0] == catalog.DEFAULT == "main"
    count = {t: sum(t in u["tracks"] for u in c["units"].values()) for t in catalog.TRACKS}
    assert count == {"main": 14, "intro": 19, "developer": 5}
    used = {t for u in c["units"].values() for t in catalog.glossary_refs(u["text"])}
    assert set(c["glossary"]) == used, set(c["glossary"]) - used


def test_right_answers_are_spread():
    """Верный ответ не должен угадываться по месту или по длине."""
    place, longest, n = [0, 0, 0], 0, 0
    for u in catalog.load()["units"].values():
        for q in u["quiz"]:
            good = next(o for o in q["options"] if o.get("right"))
            shown = next(p for p in catalog.public_quiz(u) if p["id"] == q["id"])["options"]
            place[[o["id"] for o in shown].index(good["id"])] += 1
            longest += len(good["text"]) == max(len(o["text"]) for o in q["options"])
            n += 1
    assert min(place) >= 0.2 * n and max(place) <= 0.5 * n, place
    assert longest <= 0.5 * n, (longest, n)


def test_answers_do_not_leak_and_mistakes_can_be_fixed(api):
    u = catalog.load()["units"]["b1_segments"]
    page = api.get("/api/v1/learn/units/b1_segments").json()
    assert "right" not in json.dumps(page["quiz"]) and "why" not in json.dumps(page["quiz"])
    assert api.get("/api/v1/learn").json()["next"] == "m1_first"  # по умолчанию — работа в программе, а не анатомия
    api.put("/api/v1/learn/track", json={"track": "intro"})
    good = right(u)
    bad = dict(good)
    bad["q1"] = next(o["id"] for o in u["quiz"][0]["options"] if o["id"] != good["q1"])
    r = api.post("/api/v1/learn/units/b1_segments/quiz", json={"answers": bad}).json()
    assert not r["passed"] and not r["notes"]["q1"]["right"] and r["notes"]["q1"]["why"]
    r = api.post("/api/v1/learn/units/b1_segments/quiz", json={"answers": {"q1": good["q1"]}}).json()  # остальные верные ответы запомнены
    assert r["passed"]
    p = api.get("/api/v1/learn").json()
    assert next(x for x in p["units"] if x["id"] == "b1_segments")["done"] and p["next"] == "b2_laminae"


def test_updated_lesson_is_taken_again(tmp_path):
    u = dict(catalog.load()["units"]["b1_segments"])
    p = Progress(tmp_path, "я")
    assert p.answer(u, right(u))["passed"]
    assert p.unit(u)["quiz_at"] and not p.unit({**u, "version": 2}).get("quiz_at") and p.unit({**u, "version": 2})["before"]


def test_damaged_progress_falls_back_to_copy(tmp_path):
    u = catalog.load()["units"]["b1_segments"]
    p = Progress(tmp_path, "я")
    p.answer(u, right(u))
    p.update(u, hints=1)
    p.path.write_text("{", encoding="utf-8")
    assert p.unit(u)["quiz_at"]


def test_learners_do_not_see_each_other(tmp_path):
    u = catalog.load()["units"]["b1_segments"]
    Progress(tmp_path, "Анна").answer(u, right(u))
    assert not Progress(tmp_path, "Борис").unit(u).get("quiz_at") and Progress(tmp_path, "анна").unit(u)["quiz_at"]


def test_network_server_does_not_run_learner_code(tmp_path):
    app = create_app(init_workspace(tmp_path), Settings(host="0.0.0.0", orchestrator_port=1))
    app.state.accounts.create("ученик", "верный пароль", "admin", must_change=False)
    with TestClient(app) as c:
        assert c.get("/api/v1/learn").status_code == 401
        c.post("/api/v1/auth/login", json={"name": "ученик", "password": "верный пароль"})
        d = c.get("/api/v1/learn/units/p2_python").json()
        assert d["text"] and not d["code"] and "вашей машине" in d["code_elsewhere"]
        for m, url in (("GET", ""), ("POST", "/run"), ("POST", "/reset"), ("GET", "/run"), ("GET", "/file?path=main.py")):
            assert c.request(m, f"/api/v1/learn/code/p2_python{url}").status_code == 403, url
        assert c.put("/api/v1/learn/code/p2_python/file", json={"path": "main.py", "text": "", "sha": ""}).status_code == 403
        assert c.post("/api/v1/learn/units/p2_python/check").status_code == 403


def edit(api, uid, name, changes):
    f = api.get(f"/api/v1/learn/code/{uid}/file", params={"path": name}).json()
    text = f["text"]
    for a, b in changes:
        assert a in text, a
        text = text.replace(a, b)
    r = api.put(f"/api/v1/learn/code/{uid}/file", json={"path": name, "text": text, "sha": f["sha"]})
    assert r.status_code == 200, r.text


def run(api, uid, t=150):
    assert api.post(f"/api/v1/learn/code/{uid}/run").status_code == 204
    end = time.monotonic() + t
    while time.monotonic() < end:
        s = api.get(f"/api/v1/learn/code/{uid}/run").json()
        if not s["running"]:
            return s
        time.sleep(0.2)
    raise AssertionError("программа не закончилась")


@pytest.mark.parametrize("uid", ["p2_python", "p3_task", "p4_project"])
def test_code_lesson_from_starter_to_solution(api, uid):
    assert api.get(f"/api/v1/learn/code/{uid}").json()["files"]
    s = run(api, uid)
    assert s["code"] == 0, s["text"]  # заготовка запускается, но задание не засчитывается
    r = api.post(f"/api/v1/learn/units/{uid}/check").json()
    assert not r["passed"] and any(not x["ok"] for x in r["lines"])
    edit(api, uid, *FILES[uid])
    s = run(api, uid)
    assert s["code"] == 0, s["text"]
    r = api.post(f"/api/v1/learn/units/{uid}/check").json()
    assert r["passed"], r["lines"]
    assert api.get(f"/api/v1/learn/units/{uid}").json()["task_done"]


def test_file_editing_is_safe(api, tmp_path):
    url = "/api/v1/learn/code/p2_python/file"
    f = api.get(url, params={"path": "main.py"}).json()
    (tmp_path / "Учёба/projects/p2_python/main.py").write_text("print(1)", encoding="utf-8")
    assert api.put(url, json={"path": "main.py", "text": "x", "sha": f["sha"]}).status_code == 409  # файл изменили в другой программе
    for bad in ("../p3_task/main.py", "..\\x.py", "C:/x.py", "x.exe"):
        assert api.get(url, params={"path": bad}).status_code in (400, 404)
    assert api.post("/api/v1/learn/code/p2_python/reset").status_code == 204
    assert "density" in api.get(url, params={"path": "main.py"}).json()["text"]
    kept = [p for p in (tmp_path / "Учёба/projects").iterdir() if p.name.startswith("p2_python-")]
    assert len(kept) == 1 and (kept[0] / "main.py").read_text(encoding="utf-8") == "print(1)"


def test_endless_program_can_be_stopped(api):
    f = api.get("/api/v1/learn/code/p2_python/file", params={"path": "main.py"}).json()
    api.put("/api/v1/learn/code/p2_python/file", json={"path": "main.py", "text": "import time\nprint('начало', flush=True)\nwhile True: time.sleep(1)", "sha": f["sha"]})
    api.post("/api/v1/learn/code/p2_python/run")
    time.sleep(1.5)
    assert "начало" in api.get("/api/v1/learn/code/p2_python/run").json()["text"]
    assert api.post("/api/v1/learn/code/p2_python/run").status_code == 409
    api.post("/api/v1/learn/code/p2_python/stop")
    s = api.get("/api/v1/learn/code/p2_python/run").json()
    assert not s["running"] and "остановлена" in s["note"]
