"""Серия, итоги, сравнение животных и архив проекта через сервер. Результаты расчётов подложены готовыми."""
import csv
import io as stdio
import json
import zipfile

import pytest
from fastapi.testclient import TestClient

from spinalatlas.core import io
from spinalatlas.core.paths import init_workspace
from spinalatlas.server.app import create_app
from spinalatlas.service.settings import Settings
from spinalatlas.tasks.inputs import provenance
from tests.core.test_series import peak
from tests.system.test_server import png, upload

A = "/api/v1"


@pytest.fixture
def lab(tmp_path, monkeypatch):
    ws = init_workspace(tmp_path / "ws")
    with TestClient(create_app(ws, Settings(orchestrator_port=1))) as c:
        jobs = {}

        async def queue(method, path, body=None, params=None):
            if path == "/sections":
                return {j["section"]: {"done": {"id": j["id"], "type": j["type"], "result": {"level": "L4"}, "finished_at": 1}, "open": 0, "failed": None} for j in jobs.values()}
            if path == "/jobs":
                return [j for j in jobs.values() if j["section"] == params["section"]]
            return jobs[path.split("/")[2]]
        monkeypatch.setattr(c.app.state.queue, "call", queue)

        def add(name, project, probs, neurons, area, seed, group=""):
            s = upload(c, png(tmp_path, f"{seed}.png", seed), name=name, project=project, stain="neun", um_per_px=2.0).json()
            i = f"job{seed}"
            jobs[i] = {"id": i, "type": "section.neurons", "state": "done", "section": s["id"], "title": name, "params": {}, "depends_on": [], "extra": {}}
            run = ws / "runs" / i
            run.mkdir(parents=True)
            best = max(probs, key=probs.get).split("_")[0]
            io.write_json(run / "contours.geojson", {"features": [{"properties": {"candidate": max(probs, key=probs.get), "name": "VIII", "side": "right"},
                                                                   "geometry": {"type": "Polygon", "coordinates": [[[0, 0], [1, 0], [1, 1], [0, 0]]]}}]})
            io.write_json(run / "result.json", {"level": {"best_segment": best, "refused": False, "positions": probs}, "candidates": {max(probs, key=probs.get): 1.0}, "inside": neurons, "gray_mm2": 5.0,
                                                "regions": [{"region": "VIII", "neurons": neurons, "area_share": 0.2, "area_mm2": area, "density_per_mm2": neurons / area}]})
            io.write_json(run / "inputs.json", {**provenance("section.neurons", {}), "type": "section.neurons", "params": {"quarter_turns": 0, "um_per_px": 2.0, "specimen": c.app.state.results.specimen(s)},
                                                   "files": {"image": {"path": s["image"], "sha256": s["sha256"]}}, "program": {"version": "0.0.1", "build": "сборка"}})
            return s["id"], i
        c.add = add
        yield c


def accept(c, sid, job, level):
    assert c.put(f"{A}/sections/{sid}/conclusion", json={"job": job, "level": level}).status_code == 200


def test_series_suggests_and_the_person_decides(lab):
    c = lab
    p = c.post(f"{A}/projects", json={"name": "Кошка", "animal": "1", "species": "кошка"}).json()["id"]
    a, b, d = (c.add(n, p, q, 10, 1.0, k)[0] for k, (n, q) in enumerate((("а", peak("L3")), ("б", peak("C6", "L4", 0.4)), ("в", peak("L5")))))
    e = c.get(f"{A}/projects/{p}/series").json()
    assert e["rows"] == [] and len(e["outside"]) == 3 and e["revision"] == 0
    assert c.put(f"{A}/projects/{p}/series", json={"order": [a, "чужой"]}).status_code == 422 and c.put(f"{A}/projects/{p}/series", json={"order": [a, a]}).status_code == 422
    assert c.put(f"{A}/projects/{p}/series", json={"order": [a, b, d]}).json()["revision"] == 1
    r = c.get(f"{A}/projects/{p}/series").json()
    assert [(q["own"], q["joint"]) for q in r["rows"]] == [("L3", "L3"), ("C6", "L4"), ("L5", "L5")] and r["outside"] == [] and r["enough"] == 10
    assert c.put(f"{A}/projects/{p}/series", json={"order": [a], "base": 0}).status_code == 409  # порядок уже изменили
    c.put(f"{A}/projects/{p}/series", json={"order": [d, a], "base": 1})
    assert [q["name"] for q in c.get(f"{A}/projects/{p}/series").json()["outside"]] == ["б"]


def test_only_accepted_results_reach_the_summary(lab, tmp_path):
    c = lab
    p = c.post(f"{A}/projects", json={"name": "Кошка 5", "animal": "5", "group": "опыт", "species": "кошка"}).json()["id"]
    (a, ja), (b, jb), (_, _) = c.add("первый", p, peak("L4"), 10, 1.0, 1), c.add("второй", p, peak("L5"), 90, 3.0, 2), c.add("третий", p, peak("L6"), 7, 1.0, 3)
    accept(c, a, ja, "L4")
    accept(c, b, jb, "L5")
    c.put(f"{A}/projects/{p}/series", json={"order": [b, a]})
    s = c.get(f"{A}/projects/{p}/summary").json()
    assert [q["name"] for q in s["rows"]] == ["второй", "первый"] and s["all"] == 3 and s["regions"] == ["VIII"] and not s["rows"][0]["stale"]
    r = c.get(f"{A}/projects/{p}/summary.csv")
    rows = list(csv.DictReader(stdio.StringIO(r.content.decode("utf-8-sig"))))
    assert [q["neurons"] for q in rows] == ["90", "10"] and rows[0]["animal_group"] == "опыт" and rows[0]["build"] == "сборка" and "filename" in r.headers["content-disposition"]
    original = c.app.state.sections.get(b)
    assert rows[0]["section_uid"] == original["uid"] and rows[0]["project_uid"] == c.app.state.projects.get(p)["uid"]
    assert rows[0]["image_sha256"] == original["sha256"] and rows[0]["age_source"] == "not_applied"
    assert len(rows[0]["atlas_sha256"]) == len(rows[0]["source_snapshot"]) == 64
    assert rows[0]["conclusion_revision"] == "1"
    z = zipfile.ZipFile(stdio.BytesIO(c.get(f"{A}/archive", params={"project": p}).content))
    names = z.namelist()
    assert any(n.endswith("/итоги.csv") for n in names) and any(n.endswith("/series.json") for n in names) and sum(n.endswith("/result.json") for n in names) == 3 and sum("/снимок/original.png" in n for n in names) == 3
    m = json.loads(z.read("manifest.json"))
    assert m["format"] == "spinalatlas-archive" and m["projects"][0]["name"] == "Кошка 5" and len(m["sections"]) == 3 and set(m["files"]) <= set(names)
    assert not list((c.app.state.workspace / "state" / "uploads").glob("*.zip"))  # временный архив убран


def test_animals_are_compared_as_animals(lab):
    c = lab
    seed = 10
    for name, group, sections in (("К1", "контроль", [(10, 1.0, "L4"), (90, 3.0, "L5")]), ("К2", "контроль", [(20, 1.0, "L4")]), ("О1", "опыт", [(5, 1.0, "L4"), (500, 1.0, "C5")])):
        p = c.post(f"{A}/projects", json={"name": name, "animal": name, "group": group, "species": "кошка"}).json()["id"]
        for n, area, lev in sections:
            seed += 1
            accept(c, *c.add(f"с{seed}", p, peak(lev), n, area, seed), lev)
    r = c.get(f"{A}/animals", params={"metric": "density", "grouped": False, "level_from": "L1", "level_to": "L7"}).json()
    assert [(a["name"], a["group"], a["values"]["VIII"]["value"], a["values"]["VIII"]["sections"]) for a in r["animals"]] == [("К1", "контроль", 25.0, 2), ("К2", "контроль", 20.0, 1), ("О1", "опыт", 5.0, 1)]
    one = c.get(f"{A}/projects").json()[-1]["id"]
    assert len(c.get(f"{A}/animals", params={"project": [one]}).json()["animals"]) == 1
    assert c.get(f"{A}/animals", params={"level_from": "Z1"}).status_code == 422 and c.get(f"{A}/animals", params={"stain": "myelin"}).json()["animals"][0]["accepted"] == 0
