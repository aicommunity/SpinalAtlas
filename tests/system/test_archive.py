"""Перенос проекта архивом: настоящие расчёты на одной установке, загрузка на другой."""
import io as stdio
import json
import zipfile

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from spinalatlas.core import io, synthetic
from spinalatlas.core.paths import init_workspace
from spinalatlas.server.app import create_app
from spinalatlas.server.archive import needed
from spinalatlas.server.sections import write_json
from spinalatlas.service.settings import Settings
from tests.system.test_frozen import finished, live, ws  # noqa: F401
from tests.system.test_server import png, upload

A = "/api/v1"


def load(c, data, name="проект.zip"):
    return c.post(f"{A}/archive", files={"file": (name, data, "application/zip")})


@pytest.fixture
def other(tmp_path):
    """Вторая установка. Очереди нет: принятые ею расчёты запоминаются."""
    root = init_workspace(tmp_path / "other")
    with TestClient(create_app(root, Settings(orchestrator_port=1))) as c:
        c.ws, c.rows = root, []

        async def queue(method, path, body=None, params=None):
            if path == "/jobs/adopt":
                c.rows += body["jobs"]
            return {} if path == "/sections" else []
        c.app.state.queue.call = queue
        yield c


def test_project_moves_with_results_and_markup(live, ws, other, tmp_path):  # noqa: F811
    c = live
    p = c.post(f"{A}/projects", json={"name": "Кошка: 7/а", "animal": "7", "group": "опыт", "note": "что проверить"}).json()["id"]
    io.imwrite(tmp_path / "m.png", synthetic.section("L4_M", "myelin", 3)[0])
    sid = upload(c, tmp_path / "m.png", name="Срез 7", project=p, stain="myelin", um_per_px=4.0).json()["id"]
    first = finished(c, c.post(f"{A}/sections/{sid}/process", json={"pipeline": "myelin"}).json()[0]["id"])
    g = c.get(f"{A}/sections/{sid}/contour").json()
    c.put(f"{A}/sections/{sid}/gray", json={"xy": [[x + 1, y] for x, y in g["xy"]], "quarter_turns": 0})
    j = finished(c, c.post(f"{A}/jobs/{first['id']}/again", json={}).json()["id"])
    assert c.put(f"{A}/sections/{sid}/conclusion", json={"job": j["id"], "level": "L4", "note": "принято"}).status_code == 200
    c.put(f"{A}/projects/{p}/series", json={"order": [sid]})
    data = c.get(f"{A}/archive", params={"project": p, "runs": "all"}).content
    rows = json.loads(zipfile.ZipFile(stdio.BytesIO(data)).read("manifest.json"))["jobs"]
    assert len(rows) == 2 and all(v is not None for r in rows for v in r["params"].values())  # иначе прежняя сборка откажется от незнакомых имён
    data = c.get(f"{A}/archive", params={"project": p}).content
    # на второй установке уже есть другой срез с тем же номером: перенесённый получает свой, и пути в расчёте идут к нему
    assert upload(other, png(tmp_path, "x.png", 8), name="Срез 7").json()["id"] == sid
    r = load(other, data)
    assert r.status_code == 201, r.text
    r = r.json()
    new = r["sections"][0]
    assert new["state"] == "new" and new["id"] != sid and set(new["marks"]) == {"gray", "conclusion"} and r["jobs"] == len(other.rows) == 1 and not r["notes"]
    row = other.rows[0]
    assert row["id"] == j["id"] and row["section"] == new["id"] and row["params"]["image"].startswith(f"images/{new['id']}/") and (other.ws / row["params"]["image"]).is_file() and (other.ws / row["params"]["gray"]).is_file()
    assert (other.ws / "runs" / j["id"] / "result.json").read_bytes() == (ws / "runs" / j["id"] / "result.json").read_bytes() and row["extra"]["imported"]
    q = other.get(f"{A}/projects/{r['projects'][0]['id']}").json()
    assert q["name"] == "Кошка: 7/а" and q["group"] == "опыт" and q["note"] == "что проверить" and q["sections"][0]["conclusion"]["level"] == "L4"
    assert other.get(f"{A}/projects/{q['id']}/series").json()["revision"] == 1
    # второй раз тот же архив ничего не удваивает
    again = load(other, data).json()
    assert again["sections"][0]["state"] == "known" and again["sections"][0]["marks"] == [] and again["jobs"] == 0 and again["known_jobs"] == 1
    # правка на второй установке возвращается на первую новой версией и сохраняет автора; своя более новая не затирается
    g = other.get(f"{A}/sections/{new['id']}/gray").json()
    other.put(f"{A}/sections/{new['id']}/gray", json={"xy": [[x + 5, y] for x, y in g["xy"]], "quarter_turns": 0, "base": g["revision"]})
    back = load(c, other.get(f"{A}/archive", params={"project": q["id"]}).content).json()
    assert back["sections"][0]["id"] == sid and back["sections"][0]["marks"] == ["gray"]
    mine = c.get(f"{A}/sections/{sid}/gray").json()
    assert mine["revision"] == 2 and mine["xy"][0][0] == pytest.approx(g["xy"][0][0] + 5)
    c.put(f"{A}/sections/{sid}/gray", json={"xy": g["xy"], "quarter_turns": 0, "base": 2})
    kept = load(c, other.get(f"{A}/archive", params={"project": q["id"]}).content).json()
    assert kept["sections"][0]["marks"] == [] and "новее" in kept["notes"][0]


def test_imported_result_is_a_usual_result(live, ws, tmp_path):  # noqa: F811
    """Настоящая очередь принимает расчёт из архива: карта открывается, повтор совпадает."""
    c = live
    p = c.post(f"{A}/projects", json={"name": "К1"}).json()["id"]
    io.imwrite(tmp_path / "m.png", synthetic.section("L5_M", "myelin", 3)[0])
    sid = upload(c, tmp_path / "m.png", name="Срез", project=p, stain="myelin").json()["id"]
    j = finished(c, c.post(f"{A}/sections/{sid}/process", json={"pipeline": "myelin"}).json()[0]["id"])
    data = c.get(f"{A}/archive", params={"project": p}).content
    assert c.delete(f"{A}/jobs/{j['id']}").status_code == 204 and c.delete(f"{A}/sections/{sid}").status_code == 204 and c.delete(f"{A}/projects/{p}").status_code == 204
    r = load(c, data).json()
    assert r["jobs"] == 1 and r["projects"][0]["state"] == "new"
    here = r["sections"][0]["id"]
    assert c.get(f"{A}/jobs/{j['id']}").json()["state"] == "done" and c.get(f"{A}/jobs/{j['id']}/map").json()["level"]["best_segment"] == j["result"]["level"]
    assert c.get(f"{A}/projects/{r['projects'][0]['id']}").json()["sections"][0]["work"]["done"]["id"] == j["id"]
    k = finished(c, c.post(f"{A}/jobs/{j['id']}/repeat").json()["id"])
    assert k["section"] == here and c.get(f"{A}/jobs/{k['id']}/inputs").json()["repeat"]["same"]


def test_atlas_edits_travel(live, other):  # noqa: F811
    for c in (live, other):
        assert c.get(f"{A}/archive", params={"atlas": True}).status_code == 200
    a = live.get(f"{A}/atlas/L4_M").json()
    a["labels"][0][1] += 1
    body = {k: a[k] for k in ("lines", "virtual", "labels")}
    assert live.put(f"{A}/atlas/L4_M", json={**body, "reviewed": True, "revision": a["revision"]}).status_code == 200
    r = load(other, live.get(f"{A}/archive", params={"atlas": True}).content).json()
    assert r["atlas"] == [{"id": "L4_M", "state": "taken"}]
    got = other.get(f"{A}/atlas/L4_M").json()
    assert got["reviewed"] and got["labels"][0][1] == pytest.approx(a["labels"][0][1], abs=0.01)
    assert load(other, live.get(f"{A}/archive", params={"atlas": True}).content).json()["atlas"][0]["state"] == "same"


def test_bad_archives_are_refused(other, tmp_path):
    def made(files, manifest):
        b = stdio.BytesIO()
        with zipfile.ZipFile(b, "w") as z:
            for k, v in files.items():
                z.writestr(k, v)
            if manifest is not None:
                z.writestr("manifest.json", json.dumps(manifest))
        return b.getvalue()
    base = {"format": "spinalatlas-archive", "schema": 1, "projects": [], "sections": [], "jobs": [], "snapshots": [], "atlas": [], "files": {}}
    bad = [b"not a zip", made({"a": "1"}, None), made({}, {**base, "format": "другой"}), made({}, {**base, "schema": 99}), made({"a.txt": "12"}, {**base, "files": {"a.txt": {"size": 2, "sha256": "0" * 64}}}),
           made({"../../x": "1"}, {**base, "files": {"../../x": {"size": 1, "sha256": "6b86b273ff34fce19d6b804eff5a3f5747ada4eaa22f1d49c01e52ddb7875b4b"}}}), made({}, {k: v for k, v in base.items() if k != "jobs"})]
    for data in bad:
        r = load(other, data)
        assert r.status_code == 422, r.text
    assert not list((other.ws / "state" / "uploads").iterdir()) and other.get(f"{A}/sections").json() == []


def test_only_needed_runs_are_packed():
    j = lambda i, t="section.neurons", s="a", cells=None, **extra: {"id": f"{i:016x}", "type": t, "section": s, "params": {"cells": cells and f"runs/{cells:016x}/cells.npz"}, "depends_on": [], "extra": extra}
    all_ = [j(6, repeat_of=f"{5:016x}"), j(5, cells=2), j(4, cells=3), j(3, "cells.segment"), j(2, "cells.segment"), j(1, cells=2)]
    assert [int(q["id"], 16) for q in needed(all_, {f"{1:016x}"})] == [5, 2, 1]


@pytest.fixture
def source(tmp_path):
    with TestClient(create_app(init_workspace(tmp_path / "source"), Settings(orchestrator_port=1))) as c:
        c.ws = c.app.state.workspace
        c.pid = c.post(f"{A}/projects", json={"name": "Опыт", "animal": "А"}).json()["id"]
        c.sid = upload(c, png(tmp_path), project=c.pid, stain="myelin").json()["id"]
        c.rows = []

        async def queue(method, path, body=None, params=None):
            assert path == "/jobs"
            return [j for j in c.rows if j["seq"] < params.get("before", 10 ** 6)][:params["limit"]]

        c.app.state.queue.call = queue
        yield c


def export(c, mode="last"):
    r = c.get(f"{A}/archive", params={"project": c.pid, "runs": mode})
    assert r.status_code == 200, r.text if r.status_code != 200 else ""
    return r.content


def manifest(data):
    with zipfile.ZipFile(stdio.BytesIO(data)) as z:
        return json.loads(z.read("manifest.json"))


def history(c, n):
    """Имитируем готовые задания, не запуская сотни одинаковых вычислений."""
    s = c.app.state.sections.get(c.sid)
    for i in range(1, n + 1):
        j = {"id": f"{i:016x}", "seq": i, "section": c.sid, "type": "section.myelin", "title": "Карта", "attempt": 1,
             "params": {"image": s["image"]}, "depends_on": [], "created_at": i, "extra": {}, "result": {}}
        c.rows.insert(0, j)
        root = c.ws / "runs" / j["id"]
        write_json(root / "result.json", {})
        write_json(root / "contours.geojson", {})
        write_json(root / "inputs.json", {"params": j["params"], "type": j["type"], "program": {"build": ""}, "files": {"image": {"path": s["image"], "sha256": s["sha256"]}}})


def test_same_title_different_animals(source, other, tmp_path):
    old = other.post(f"{A}/projects", json={"name": "Опыт", "animal": "Б"}).json()["id"]
    own = upload(other, png(tmp_path, "own.png", 4), project=old).json()["id"]
    data = export(source)
    r = load(other, data)
    assert r.status_code == 201, r.text
    pid = r.json()["projects"][0]["id"]
    assert pid != old and other.app.state.projects.get(pid)["animal"] == "А"
    assert [s["id"] for s in other.app.state.sections.all() if s["project"] == old] == [own]
    assert load(other, data).json()["projects"][0]["id"] == pid
    assert len(other.app.state.projects.all()) == 2


def test_adoption_failure_leaves_no_changes(source, other):
    history(source, 1)
    data = export(source)
    call = other.app.state.queue.call

    async def unavailable(method, path, body=None, params=None):
        if path == "/jobs/adopt":
            raise HTTPException(422, "не удалось зарегистрировать")
        return await call(method, path, body, params)

    other.app.state.queue.call = unavailable
    assert load(other, data).status_code == 422
    assert not other.app.state.projects.all() and not other.app.state.sections.all()
    assert not (other.ws / "runs" / source.rows[0]["id"]).exists()
    other.app.state.queue.call = call
    assert load(other, data).json()["jobs"] == 1
    assert len(other.app.state.projects.all()) == len(other.app.state.sections.all()) == len(other.rows) == 1


@pytest.mark.parametrize("committed", [True, False])
def test_lost_response_and_restart(source, other, committed):
    history(source, 1)
    data = export(source)
    receipts = {}

    async def lost(method, path, body=None, params=None):
        if path == "/jobs/adopt" and committed:
            receipts[body["operation"]] = body["jobs"]
        raise HTTPException(503, "связь прервана")

    other.app.state.queue.call = lost
    assert load(other, data).status_code == 503
    assert not other.app.state.projects.all() and not other.app.state.sections.all()
    with TestClient(create_app(other.ws, Settings(orchestrator_port=1))) as restarted:
        async def recovery(method, path, body=None, params=None):
            if path.startswith("/imports/"):
                return path.split("/")[2] in receipts
            if path == "/jobs/adopt":
                receipts[body["operation"]] = body["jobs"]
                return [j["id"] for j in body["jobs"]]
            return {} if path == "/sections" else []

        restarted.app.state.queue.call = recovery
        assert len(restarted.get(f"{A}/sections").json()) == int(committed)
        assert load(restarted, data).status_code == 201
        assert len(receipts) == len(restarted.app.state.sections.all()) == 1
        assert (other.ws / "runs" / source.rows[0]["id"] / "result.json").is_file()


def test_restart_completes_interrupted_publication(source, other, monkeypatch):
    history(source, 1)
    data = export(source)

    def interrupt(op, committed):
        assert committed
        stage = other.ws / "state" / "imports" / op["operation"]
        first = next(stage.glob("projects/*/project.json"))
        dst = other.ws / first.relative_to(stage)
        dst.parent.mkdir(parents=True, exist_ok=True)
        first.replace(dst)
        raise HTTPException(503, "прервано после публикации первого файла")

    monkeypatch.setattr(other.app.state.transfer, "_finish", interrupt)
    assert load(other, data).status_code == 503
    with TestClient(create_app(other.ws, Settings(orchestrator_port=1))) as restarted:
        restarted.app.state.queue.call = other.app.state.queue.call
        assert len(restarted.get(f"{A}/sections").json()) == len(restarted.app.state.projects.all()) == 1
        assert not (other.ws / "state" / "imports" / "current.json").exists()
        assert len(other.rows) == 1 and load(restarted, data).json()["known_jobs"] == 1


@pytest.mark.parametrize("n", [0, 1, 500, 501])
def test_all_history_pages(source, n, monkeypatch):
    history(source, n)
    if n:
        source.app.state.sections.save_annotation(source.sid, "conclusion", {"job": source.rows[-1]["id"], "level": "L4", "note": "OK"}, "author", 0)
    monkeypatch.setattr("spinalatlas.server.routes.archive._accepted", lambda *_: [])
    assert len(manifest(export(source, "all"))["jobs"]) == n
    assert {j["id"] for j in manifest(export(source))["jobs"]} == ({f"{1:016x}", f"{n:016x}"} if n else set())
    if n == 501:
        cells, base, edit = source.rows[-1], source.rows[-2], source.rows[0]
        source.app.state.sections.save_annotation(source.sid, "conclusion", {"job": base["id"], "level": "L4"}, "author", 1)
        cells["type"] = "cells.segment"
        (source.ws / "runs" / cells["id"] / "cells.npz").write_bytes(b"cells")
        base["type"] = "section.neurons"
        base["params"]["cells"] = f"runs/{cells['id']}/cells.npz"
        edit["type"] = "section.borders"
        edit["params"]["base"] = base["id"]
        rows = manifest(export(source))["jobs"]
        assert [j["id"] for j in rows] == [edit["id"], base["id"], cells["id"]]
        assert [j["dependencies"] for j in rows] == [[base["id"]], [cells["id"]], []]
        source.rows.pop()
        r = source.get(f"{A}/archive", params={"project": source.pid})
        assert r.status_code == 409 and cells["id"] in r.json()["detail"]


def test_available_attempt_logs_are_restored(source, other):
    history(source, 1)
    j = source.rows[0]
    j["attempt"] = 2
    for i in [1, 2]:
        p = source.ws / "state" / "logs" / f"{j['id']}.{i}.log"
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(str(i), encoding="utf-8")
    data = export(source, "all")
    assert len(manifest(data)["jobs"][0]["logs"]) == 2
    assert load(other, data).status_code == 201
    for i in [1, 2]:
        assert (other.ws / "state" / "logs" / f"{j['id']}.{i}.log").read_text(encoding="utf-8") == str(i)



def test_age_needs_a_newer_build(live, ws, other, tmp_path):  # noqa: F811
    """Прежние сборки не знают возраста. Чтобы они сказали «обновите программу», а не показали ошибку, у такого архива другой номер формата."""
    c = live
    io.imwrite(tmp_path / "m.png", synthetic.section("L4_M", "myelin", 3)[0])
    made = {}
    for name, age in (("Без возраста", ""), ("Взрослая", "adult")):
        p = c.post(f"{A}/projects", json={"name": name, "age_group": age}).json()["id"]
        if made:
            c.put(f"{A}/sections/{made['id']}", json={"name": "Срез", "project": p, "stain": "myelin"})
        else:
            made = upload(c, tmp_path / "m.png", name="Срез", project=p, stain="myelin").json()
        finished(c, c.post(f"{A}/sections/{made['id']}/process", json={"pipeline": "myelin", "params": {"candidates": 1}}).json()[0]["id"])
        data = c.get(f"{A}/archive", params={"project": p}).content
        assert json.loads(zipfile.ZipFile(stdio.BytesIO(data)).read("manifest.json"))["schema"] == (2 if age else 1)
    r = load(other, data)
    assert r.status_code == 201 and other.rows[0]["params"]["age_group"] == "adult"
    assert other.get(f"{A}/projects/{r.json()['projects'][0]['id']}").json()["age_group"] == "adult"
