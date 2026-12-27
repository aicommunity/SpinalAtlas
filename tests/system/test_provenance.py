"""Проверка цепочки от снимка до заключения на независимых рабочих пространствах."""
import csv
import json
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest
from fastapi.testclient import TestClient

from spinalatlas.core import io
from spinalatlas.core.paths import init_workspace
from spinalatlas.server.app import create_app
from spinalatlas.server.sections import SectionError
from spinalatlas.service.settings import Settings
from tests.system.test_server import png, upload

A = "/api/v1"


@pytest.fixture
def specimen(tmp_path, monkeypatch):
    ws = init_workspace(tmp_path / "ws")
    with TestClient(create_app(ws, Settings(orchestrator_port=1))) as c:
        project = c.post(A + "/projects", json={"name": "Проект", "animal": "a", "species": "кошка", "age_group": "young"}).json()
        s = upload(c, png(tmp_path), name="project-1", stain="myelin", project=project["id"], um_per_px=4).json()
        params = {"image": s["image"], "age_group": "young", "um_per_px": 4, "quarter_turns": 0}
        if "uid" in s:
            params["specimen"] = c.app.state.results.specimen(s)
        job = {"id": "test1", "section": s["id"], "state": "done", "type": "section.myelin", "result": {"refused": False, "level": "L4"},
               "params": params, "extra": {}, "created_by": s["created_by"], "title": "карта"}
        run = ws / "runs" / job["id"]
        run.mkdir()
        io.write_json(run / "inputs.json", {"params": params, "files": {"image": {"path": s["image"], "sha256": s["sha256"]}},
                                             "type": job["type"], "program": {"build": "test"}})
        io.write_json(run / "result.json", {"id": "test", "candidates": {"L4_M": 1.0}, "level": {"refused": False, "best_segment": "L4"},
                                             "regions": [{"name": "I", "area_mm2": 1.0}]})

        async def queue(method, path, body=None, params=None):
            if path == "/sections":
                return {s["id"]: {"done": job.copy(), "open": 0, "failed": None}}
            if path == "/jobs":
                return [job]
            assert path == "/jobs/test1"
            return job
        monkeypatch.setattr(c.app.state.queue, "call", queue)
        yield c, s, job, run


def accept(c, s, level="L4"):
    return c.put(f"{A}/sections/{s['id']}/conclusion", json={"job": "test1", "level": level})


def test_reused_name_never_inherits_a_map(specimen, tmp_path):
    c, s, job, run = specimen
    assert accept(c, s).status_code == 200
    assert c.delete(f"{A}/sections/{s['id']}").status_code == 204
    b = upload(c, png(tmp_path, "b.png", 9), name=s["name"], project=s["project"], stain="myelin", um_per_px=4).json()
    assert b["sha256"] != s["sha256"]
    assert accept(c, b).status_code in (409, 422)
    assert c.get(f"{A}/projects/{s['project']}").json()["sections"][0]["work"]["done"] is None
    assert c.delete(A + "/jobs/test1").status_code == 409
    trash = c.get(A + "/trash").json()
    assert len(trash) == 1 and trash[0]["kind"] == "section"
    assert c.post(f"{A}/trash/{trash[0]['id']}/restore").json()["id"] == s["id"]
    back = c.get(f"{A}/sections/{s['id']}").json()
    assert back["uid"] == s["uid"] != b["uid"]
    assert back["conclusion"]["job"] == job["id"]
    assert c.get(A + "/jobs/test1/inputs").json()["stale"] == []


def test_changed_file_is_not_its_old_image(specimen):
    c, s, job, run = specimen
    (c.app.state.workspace / s["image"]).write_bytes(b"replaced")
    assert accept(c, s).status_code == 409


def test_change_of_species_and_unknown_age_invalidate_result(specimen):
    c, s, job, run = specimen
    assert c.put(f"{A}/projects/{s['project']}", json={"name": "Проект", "animal": "a", "species": "мышь", "age_group": "unknown"}).status_code == 200
    assert {"species", "age_group"} <= {v["what"] for v in c.get(A + "/jobs/test1/inputs").json()["stale"]}
    assert accept(c, s).status_code == 409


def test_stale_is_out_of_every_table(specimen):
    c, s, job, run = specimen
    p = f"{A}/projects/{s['project']}/summary"
    assert accept(c, s).status_code == 200
    assert len(c.get(p).json()["rows"]) == 1
    assert c.put(f"{A}/sections/{s['id']}", json={"name": s["name"], "project": s["project"], "stain": "neun", "um_per_px": 2}).status_code == 200
    assert not list(csv.DictReader(c.get(p + ".csv").text.splitlines()))
    assert not c.get(p).json()["rows"]
    assert c.get(A + "/animals").json()["animals"][0]["values"] == {}
    assert c.get(f"{A}/sections/{s['id']}").json()["conclusion"]["job"] == job["id"]


def test_refusal_prevents_acceptance(specimen):
    c, s, job, run = specimen
    job["result"]["refused"] = True
    data = json.loads((run / "result.json").read_text(encoding="utf-8"))
    data["level"]["refused"] = True
    io.write_json(run / "result.json", data)
    assert accept(c, s).status_code == 409


def test_concurrent_annotation_only_has_one_winner(specimen):
    c, s, job, run = specimen
    gate = Barrier(8)

    def save(n):
        gate.wait(timeout=10)
        try:
            return c.app.state.sections.save_annotation(s["id"], "points", {"points": [n]}, "a", 0)["revision"]
        except SectionError as exc:
            return exc.status
    with ThreadPoolExecutor(max_workers=8) as pool:
        assert sorted(pool.map(save, range(8))) == [1] + [409] * 7
