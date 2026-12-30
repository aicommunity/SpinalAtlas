"""Проверка цепочки от снимка до заключения на независимых рабочих пространствах."""
import csv
import json
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from spinalatlas.core import io, report, synthetic
from spinalatlas.core.paths import init_workspace
from spinalatlas.server.app import create_app
from spinalatlas.server.sections import SectionError
from spinalatlas.service.settings import Settings
from spinalatlas.tasks.builtin import MyelinParams
from spinalatlas.tasks.inputs import provenance
from tests.system.test_frozen import finished, live, ws  # noqa: F401
from tests.system.test_server import png, upload

A = "/api/v1"


@pytest.fixture
def specimen(tmp_path, monkeypatch):
    workspace = init_workspace(tmp_path / "ws")
    with TestClient(create_app(workspace, Settings(orchestrator_port=1))) as c:
        project = c.post(A + "/projects", json={"name": "Проект", "animal": "a", "species": "кошка", "age_group": "young"}).json()
        s = upload(c, png(tmp_path), name="project-1", stain="myelin", project=project["id"], um_per_px=4).json()
        params = {"image": s["image"], "age_group": "young", "um_per_px": 4, "quarter_turns": 0}
        params["specimen"] = c.app.state.results.specimen(s)
        job = {"id": "test1", "section": s["id"], "state": "done", "type": "section.myelin", "result": {"refused": False, "level": "L4"},
               "params": params, "extra": {}, "created_by": s["created_by"], "title": "карта"}
        run = workspace / "runs" / job["id"]
        run.mkdir()
        io.write_json(run / "inputs.json", {"params": params, **provenance(job["type"], params), "files": {"image": {"path": s["image"], "sha256": s["sha256"]}},
                                             "type": job["type"], "program": {"build": "test"}})
        io.write_json(run / "result.json", {"id": "test", "candidates": {"L4_M": 1.0}, "level": {"refused": False, "best_segment": "L4"},
                                             "regions": [{"name": "I", "area_mm2": 1.0}]})
        io.write_json(run / "contours.geojson", {"features": [{"properties": {"candidate": "L4_M", "name": "I", "side": "left"},
                                                               "geometry": {"type": "Polygon", "coordinates": [[[0, 0], [1, 0], [1, 1], [0, 0]]]}}]})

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


@pytest.mark.parametrize("old", [True, False])
def test_unconfirmed_or_changed_resources_are_excluded(specimen, old):
    c, s, job, run = specimen
    meta = json.loads((run / "inputs.json").read_text(encoding="utf-8"))
    assert meta["age_source"] == "project" and len(meta["resources"]["atlas"]) == 64
    assert provenance("section.myelin", {"age_group": "adult"})["age_source"] == "parameter"
    if old:
        meta.pop("resources")
    else:
        meta["resources"]["atlas"] = "0" * 64
    io.write_json(run / "inputs.json", meta)
    stale = c.get(A + "/jobs/test1/inputs").json()["stale"]
    assert stale == (None if old else [{"what": "resources"}])
    assert accept(c, s).status_code == 409
    assert c.post(A + "/jobs/test1/repeat").status_code == 409


def test_same_pixels_do_not_allow_comparing_another_specimen(specimen):
    c, s, job, run = specimen
    meta = json.loads((run / "inputs.json").read_text(encoding="utf-8"))
    other = run.parent / "other"
    other.mkdir()
    meta["params"]["specimen"]["uid"] = "b" * 32
    io.write_json(other / "inputs.json", meta)
    assert c.get(A + "/compare/test1/other").status_code == 409
    meta["params"].pop("specimen")
    io.write_json(other / "inputs.json", meta)
    assert not c.app.state.results.matches("other", s)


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
    assert c.get(f"{A}/projects/{s['project']}").json()["counts"]["accepted"] == 0
    assert not c.get(p).json()["rows"]
    assert c.get(A + "/animals").json()["animals"][0]["values"] == {}
    assert c.get(f"{A}/sections/{s['id']}").json()["conclusion"]["job"] == job["id"]


def test_corrected_map_keeps_automatic_neuron_source(specimen, monkeypatch):
    c, s, job, run = specimen
    original = job | {"type": "section.neurons", "params": {**job["params"], "cells": "runs/detected/cells.npz"}}
    border = job | {"id": "redrawn", "type": "section.borders", "params": {**job["params"], "base": job["id"]}}
    for j in (original, border, dict(original, id="detected", type="section.detect")):
        folder = run.parent / j["id"]
        folder.mkdir(exist_ok=True)
        io.write_json(folder / "inputs.json", {**provenance(j["type"], j["params"]), "params": j["params"], "type": j["type"], "files": {"image": {"sha256": s["sha256"]}}})

    async def queue(method, path, body=None, params=None):
        if method == "POST":
            return body["items"]
        return original if path == "/jobs/test1" else border
    monkeypatch.setattr(c.app.state.queue, "call", queue)
    again = f"{A}/jobs/redrawn/again"
    request = {"params": {"min_mass": 0.6}}
    item = c.post(again, json=request).json()
    assert item["type"] == "section.neurons" and item["depends_on"] == ["detected"]
    assert item["params"]["cells"] == original["params"]["cells"] and not item["params"].get("points")
    assert c.post(again, json={**request, "source": "points"}).status_code == 422
    original["params"]["cells"] = "runs/absent/cells.npz"
    assert c.post(again, json=request).status_code == 409


def test_wrong_pipeline_does_not_label_a_different_stain(specimen):
    c, s, job, run = specimen
    meta = json.loads((run / "inputs.json").read_text(encoding="utf-8"))
    meta.update(provenance("section.neurons", {}), type="section.neurons")
    io.write_json(run / "inputs.json", meta)
    response = accept(c, s)
    assert response.status_code == 409 and "окраска" in response.text


def test_refusal_prevents_acceptance(specimen):
    c, s, job, run = specimen
    job["result"]["refused"] = True
    data = json.loads((run / "result.json").read_text(encoding="utf-8"))
    data["level"]["refused"] = True
    io.write_json(run / "result.json", data)
    assert accept(c, s).status_code == 409


@pytest.mark.parametrize("problem", ["position", "invalid", "missing", "open"])
def test_legacy_map_is_kept_but_excluded_from_all_totals(specimen, problem):
    c, s, job, run = specimen
    assert accept(c, s).status_code == 200
    prefix = f"{A}/projects/{s['project']}"
    assert len(c.get(prefix + "/summary").json()["rows"]) == 1
    path = run / "contours.geojson"
    if problem == "missing":
        path.unlink()
    elif problem == "position":
        result = json.loads((run / "result.json").read_bytes())
        result["level"]["best_segment"] = "L3"
        io.write_json(run / "result.json", result)
    else:
        geo = json.loads(path.read_bytes())
        ring = [[0, 0], [2, 1], [1, 1], [2, 0], [0, 0]] if problem == "invalid" else [[0, 0], [2, 0], [0, 1]]
        geo["features"][0]["geometry"]["coordinates"] = [ring]
        io.write_json(path, geo)
    assert accept(c, s).status_code == 409
    summary = c.get(prefix + "/summary").json()
    assert not summary["rows"] and summary["excluded"][0]["reason"]
    assert not list(csv.DictReader(c.get(prefix + "/summary.csv").text.splitlines()))
    assert not c.get(f"{A}/animals").json()["animals"][0]["values"]
    assert c.get(f"{A}/sections/{s['id']}").json()["conclusion"]["job"] == job["id"]
    params = c.app.state.results.repeat(job)["params"]
    assert "map_version" in params and params["map_version"] is None


def test_checked_repeat_preserves_the_new_map_version(specimen):
    c, _, job, run = specimen
    meta = json.loads((run / "inputs.json").read_bytes())
    meta["params"]["map_version"] = 1
    io.write_json(run / "inputs.json", meta)
    params = c.app.state.results.repeat(job)["params"]
    assert params["map_version"] == 1 and params["research_version"] is None
    for pipeline in c.get(A + "/pipelines").json():
        assert not {"map_version", "research_version"}.intersection(pipeline["params"]["properties"])


@pytest.mark.parametrize("version", [1, 2, 3])
def test_research_repeat_tracks_numeric_resources(specimen, version):
    c, _, job, run = specimen
    meta = json.loads((run / "inputs.json").read_bytes())
    meta["params"].update(map_version=1, research_version=version)
    assert "research" not in provenance(job["type"], meta["params"])["resources"]
    meta["params"]["age_group"] = "adult"
    meta.update(provenance(job["type"], meta["params"]))
    io.write_json(run / "inputs.json", meta)
    assert c.app.state.results.repeat(job)["params"]["research_version"] == version
    other = {**meta["params"], "research_version": 1 if version != 1 else 2}
    assert provenance(job["type"], other)["resources"] == meta["resources"]
    assert c.get(A + "/jobs/test1/inputs").json()["stale"] == []
    meta["resources"]["research"]["section/atlas.npz"] = "0" * 64
    io.write_json(run / "inputs.json", meta)
    assert c.get(A + "/jobs/test1/inputs").json()["stale"] == [{"what": "resources"}]
    assert c.post(A + "/jobs/test1/repeat").status_code == 409


def test_myelin_version_is_internal_and_strict():
    assert MyelinParams(image="a.png").model_dump()["research_version"] == 4
    assert "research_version" not in MyelinParams.model_json_schema()["properties"]
    for version in (None, 1, 2, 3, 4):
        assert MyelinParams(image="a.png", research_version=version).research_version == version
    for invalid in (False, True, 0, "1", 1.0, 5):
        with pytest.raises(ValidationError):
            MyelinParams(image="a.png", research_version=invalid)


@pytest.mark.parametrize("version", [None, 1, 2, 3, 4])
def test_only_exact_replay_uses_the_frozen_myelin_version(specimen, monkeypatch, version):
    c, s, job, run = specimen
    meta = json.loads((run / "inputs.json").read_bytes())
    meta["params"].update(map_version=2, research_version=version)
    io.write_json(run / "inputs.json", meta)
    job["params"].update(map_version=2, research_version=version)

    async def queue(method, path, body=None, params=None):
        if method == "POST":
            return [{**i, "params": MyelinParams.model_validate(i["params"]).model_dump()} for i in body["items"]]
        return job

    monkeypatch.setattr(c.app.state.queue, "call", queue)
    direct = {"type": job["type"], "params": job["params"]}
    assert c.post(A + "/jobs", json={"items": [direct]}).status_code == (201 if version == 4 else 422)
    assert c.post(A + "/jobs/test1/repeat").raise_for_status().json()["params"]["research_version"] == version
    changed = {"params": {"research_version": version}}
    assert c.post(A + "/jobs/test1/again", json=changed).raise_for_status().json()["params"]["research_version"] == 4
    fresh = c.post(f"{A}/sections/{s['id']}/process", json={**changed, "pipeline": "myelin"})
    assert fresh.raise_for_status().json()[0]["params"]["research_version"] == 4


def test_report_preserves_the_original_version_and_checks_ventral_fields():
    note = {"version": 1, "segment": "T9", "status": "review", "message": "Проверить."}
    level = {"best_segment": "T6", "research": note}
    old = ('<section class="warn"><h2>Дополнительная оценка — T9</h2><p>Расходится с основной оценкой. Проверить. '
           'Расчёт исследовательский. Построение карты и заданные человеком ограничения сохранены.</p></section>')
    assert report.research(level) == old
    probes = {"before": "T6", "probes": ["T8", "T10"], "changed": True, "review": True}
    note["ventral"] = probes
    assert report.research(level) == old
    note["version"] = 2
    html = report.research(level)
    assert "До проверки T6, сужение T8, расширение T10." in html
    assert "изменилась" in html and "Проверьте обводку" in html
    note["ventral"] = {**probes, "probes": [], "changed": False}
    assert "получить оценки не удалось" in report.research(level)
    for invalid in (None, 5, {"before": None}, {**probes, "before": "<tag>"}, {**probes, "changed": 0},
                    {**probes, "review": "Да"}, {**probes, "probes": ["T7"]}, {**probes, "probes": ["T8", "<script>"]}):
        note["ventral"] = invalid
        assert report.research(level) == old


def test_report_distinguishes_the_original_mass_from_the_updated_peak():
    check = {"before": "L4", "shape": "T1", "after": "T2", "review": True}
    probes = {"before": "T1", "probes": ["T2", "T1"], "changed": False, "review": False}
    note = {"version": 2, "segment": "T1", "status": "review", "baseline": "T2", "mass_within_1_baseline": 0.815,
            "ventral": probes, "profile_check": check}
    level = {"best_segment": "T1", "research": note}
    old = report.research(level)
    assert "Вентральные рога." in old and "Проверка профиля." not in old
    note["version"] = 3
    html = report.research(level)
    assert "Пик до поправки L4, по нормированной форме T1, пик после поправки T2." in html
    assert "До поправки на L4 и его соседей приходилось 82 % веса." in html
    assert "Сверьте контуры и отдел" in html and "сужение T2, расширение T1" in html
    assert report.research({**level, "refused": True}) == ""
    for status in ("refused", "unavailable", None):
        assert "Проверка профиля." not in report.research({**level, "research": {**note, "status": status}})
    for mass in (None, True, "0.83", -0.5, 1.1, float("nan")):
        note["mass_within_1_baseline"] = mass
        assert "% веса" not in report.research(level)
    for invalid in (None, {}, "T1", {**check, "shape": "T14"}, {**check, "before": "<tag>"},
                    {**check, "after": "L1"}, {**check, "review": 1}):
        note["profile_check"] = invalid
        assert report.research(level) == old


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


@pytest.mark.parametrize("stain,species", [("myelin", ""), ("myelin", "кошка"), ("neun", "мышь"), ("neun", "кошка")])
def test_refused_run_keeps_contours_but_not_map(live, tmp_path, stain, species):  # noqa: F811
    c = live
    img, truth = synthetic.section("L4_M", stain, 3)
    io.imwrite(tmp_path / "a.png", img)
    pid = c.post(A + "/projects", json={"name": "Проект", "species": species, "age_group": "young"}).json()["id"]
    s = upload(c, tmp_path / "a.png", project=pid, stain=stain).json()
    url = f"{A}/sections/{s['id']}"
    if stain == "neun":
        pts = [{"x": q["x"], "y": q["y"]} for q in truth["neurons"]]
        assert c.put(url + "/points", json={"points": pts}).is_success
    job = c.post(url + "/process", json={"pipeline": "myelin" if stain == "myelin" else "neurons-from-points", "params": {"min_mass": 1.0}})
    j = finished(c, job.json()[0]["id"])
    assert j["result"]["refused"] and j["result"]["level"] is None and j["result"]["reason"]
    prefix = f"{A}/jobs/{j['id']}"
    m = c.get(prefix + "/map").json()
    assert m["gray"] and not any(m[k] for k in ("regions", "table", "neurons", "candidates"))
    assert not c.get(prefix + "/sources").json()["sources"]
    assert c.get(prefix + "/figure.svg").status_code == 409
    assert c.get(prefix + "/borders").status_code == 409
    assert c.put(url + "/conclusion", json={"level": "L4", "job": j["id"]}).status_code == 409
    assert not c.get(f"{A}/projects/{pid}/summary").json()["rows"]
    assert not (c.app.state.workspace / "runs" / j["id"] / "labels.tif").exists()
    if not species:
        repeated = c.post(prefix + "/repeat")
        assert repeated.status_code == 201
        second = finished(c, repeated.json()["id"])
        assert second["result"]["refused"] and second["result"]["reason"] == m["reason"]
        assert j["params"]["age_group"] is None and "неизвестен" in m["reason"]
