"""Пересчёт карты с актуальными данными проекта и возрастом отдельного среза."""
import json
import shutil

import pytest

from spinalatlas.core import io
from spinalatlas.tasks.inputs import provenance
from tests.system.test_provenance import A
from tests.system.test_provenance import specimen as specimen


@pytest.mark.parametrize("old_source,previous,current,species,params,expected", [
    ("parameter", "young", "unknown", "кошка", {}, "confirm"),
    ("parameter", "adult", "", "кошка", {"candidates": 1}, "confirm"),
    ("parameter", "young", "unknown", "кошка", {"age_group": None}, None),
    ("parameter", "young", "unknown", "кошка", {"age_group": "adult"}, "adult"),
    ("parameter", "adult", "unknown", "кошка", {"age_group": "adult"}, "adult"),
    ("parameter", "young", "adult", "кошка", {}, "adult"),
    ("parameter", "young", "adult", "кошка", {"age_group": "young"}, "adult"),
    ("project", "adult", "unknown", "кошка", {}, "confirm"),
    ("project", "adult", "unknown", "кошка", {"age_group": None}, None),
    ("project", "adult", "young", "кошка", {"age_group": None}, "young"),
    ("unknown", None, "unknown", "кошка", {}, None),
    ("parameter", "adult", "unknown", "крыса", {}, None),
    ("parameter", "young", "unknown", "", {}, None),
])
def test_again_explicit_age(specimen, monkeypatch, old_source, previous, current, species, params, expected):
    c, s, job, run = specimen
    meta = {"name": "Проект", "species": species, "age_group": current}
    assert c.put(f"{A}/projects/{s['project']}", json=meta).status_code == 200
    before = c.app.state.results.specimen(s)
    before.update(species="кошка", age_group=previous if old_source == "project" else "unknown")
    old = dict(job["params"], specimen=before, age_group=previous)
    job["params"] = old
    snapshot = json.loads((run / "inputs.json").read_text(encoding="utf-8"))
    snapshot.update(provenance(job["type"], old), params=old)
    assert snapshot["age_source"] == old_source
    io.write_json(run / "inputs.json", snapshot)
    submitted = []

    async def queue(method, path, body=None, params=None):
        if method == "POST":
            submitted.extend(body["items"])
            return body["items"]
        return job

    monkeypatch.setattr(c.app.state.queue, "call", queue)
    response = c.post(A + "/jobs/test1/again", json={"params": params})
    if expected == "confirm":
        assert response.status_code == 409 and "age_group" in response.text
        assert not submitted
    else:
        assert response.status_code == 201 and len(submitted) == 1
        assert submitted[0]["params"]["age_group"] == expected
    assert json.loads((run / "inputs.json").read_text(encoding="utf-8")) == snapshot


@pytest.mark.parametrize("mismatch", ["uid", "sha256", "image"])
def test_again_checks_section_before_age(specimen, mismatch):
    c, s, job, run = specimen
    meta = {"name": "Проект", "species": "кошка", "age_group": "unknown"}
    assert c.put(f"{A}/projects/{s['project']}", json=meta).status_code == 200
    snapshot = json.loads((run / "inputs.json").read_text(encoding="utf-8"))
    snapshot["params"]["specimen"] = c.app.state.results.specimen(s)
    snapshot.update(provenance(job["type"], snapshot["params"]))
    assert snapshot["age_source"] == "parameter"
    if mismatch == "image":
        snapshot["files"]["image"]["sha256"] = "0" * 64
    else:
        snapshot["params"]["specimen"][mismatch] = "different"
    io.write_json(run / "inputs.json", snapshot)
    response = c.post(A + "/jobs/test1/again", json={})
    assert response.status_code == 409 and "соответствие карты и снимка" in response.text


def _batch_setup(specimen, monkeypatch, borders=False):
    c, s, job, run = specimen
    meta = {"name": "Проект", "species": "кошка", "age_group": "unknown"}
    assert c.put(f"{A}/projects/{s['project']}", json=meta).status_code == 200
    job["params"]["map_version"] = "previous"
    other = {**job, "id": "test2"}
    if borders:
        other.update(type="section.borders", params={"base": "test1"})
    shutil.copytree(run, run.parent / "test2")
    submitted = []

    async def queue(method, path, body=None, params=None):
        if method == "POST":
            submitted.append(body["items"])
            return body["items"]
        return {"/jobs/test1": job, "/jobs/test2": other}[path]

    monkeypatch.setattr(c.app.state.queue, "call", queue)
    return c, s, meta, submitted


def test_preflight_is_bound_to_each_job_and_current_specimen(specimen, monkeypatch):
    c, s, meta, submitted = _batch_setup(specimen, monkeypatch)
    items = [{"job_id": name} for name in ("test1", "test2")]
    check = c.post(A + "/jobs/again/check", json={"items": items})
    assert check.status_code == 200
    reviews = check.json()
    assert [r["job_id"] for r in reviews] == ["test1", "test2"]
    assert all(r["previous"] == "young" and r["choose"] and not r["project_age"] for r in reviews)
    assert not submitted
    for item, review in zip(items, reviews):
        item["age_check"] = review["age_check"]
    first, second = items
    first["params"] = {"age_group": "adult", "candidates": 1}

    def batch(rows):
        return c.post(A + "/jobs/again/batch", json={"items": rows})

    assert batch([first, first]).status_code == 422
    assert batch([first, {**second, "params": {"age_group": "unknown"}}]).status_code == 422
    assert batch(items).status_code == 409  # пропущен выбор только у последнего
    second["params"] = {"age_group": None}
    assert batch([first, {**second, "age_check": first["age_check"]}]).status_code == 409
    assert not submitted
    assert batch(items).status_code == 201
    assert len(submitted) == 1
    assert [row["params"]["age_group"] for row in submitted[0]] == ["adult", None]
    assert all("map_version" not in row["params"] for row in submitted[0])
    assert submitted[0][0]["params"]["candidates"] == 1
    meta["age_group"] = "adult"
    assert c.put(f"{A}/projects/{s['project']}", json=meta).status_code == 200
    assert batch(items).status_code == 409
    assert c.post(A + "/jobs/test1/again", json=first).status_code == 409
    assert len(submitted) == 1


def test_borders_preserve_active_edits_or_check_original_age(specimen, monkeypatch):
    c, _, _, submitted = _batch_setup(specimen, monkeypatch, borders=True)
    st = c.app.state
    monkeypatch.setattr(st.results, "stale", lambda *_: [{"what": "um_per_px"}])
    old = st.sections.annotation
    monkeypatch.setattr(st.sections, "annotation", lambda sid, k: {"job": "test1"} if k == "borders" else old(sid, k))
    monkeypatch.setattr(st.results, "with_borders", lambda job, _: {"kept": job["id"]})
    path = A + "/jobs/test2/again"
    assert c.post(path, json={}).json() == {"kept": "test1"}
    assert c.post(path, json={"params": {"position": None}}).status_code == 409
    monkeypatch.setattr(st.results, "stale", lambda *_: [{"what": "age_group"}])
    assert c.post(path, json={}).status_code == 409
    assert len(submitted) == 1
    assert c.post(path, json={"params": {"age_group": "young"}}).status_code == 201
    assert submitted[1][0]["params"]["age_group"] == "young"
    assert submitted[1][0]["extra"]["after"] == "test2"
