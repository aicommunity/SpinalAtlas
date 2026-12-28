"""Перенос готовых расчётов, независимых веток разметки и журналов."""

import hashlib
import io
import json
import zipfile

import pytest
import yaml

from spinalatlas.server.archive_files import portable
from tests.system import test_archive
from tests.system.test_archive import A, export, history, load, manifest

source, other = test_archive.source, test_archive.other


def request(client, data, preview=False, choices=None, inspect=None):
    query = {"preview": preview}
    if inspect:
        query["inspect"] = inspect
    form = {} if choices is None else {"resolutions": json.dumps(choices)}
    return client.post(f"{A}/archive", params=query, files={"file": ("sample.zip", data, "application/zip")}, data=form)


def save(c, route, x, revision):
    answer = c.put(route, json={"base": revision, "points": [{"x": x, "y": 2}]})
    assert answer.status_code == 200
    return answer.json()


def branches(source, other):
    url = f"{A}/sections/{source.sid}/control"
    save(source, url, 1, 0)
    data = export(source)
    assert load(other, data).status_code == 201
    mine = save(other, url, 2, 1)
    theirs = save(source, url, 3, 1)
    return url, mine, theirs, export(source)


@pytest.mark.parametrize("decision", ["current", "incoming"])
def test_parallel_branches_preserve_both_and_repeat(source, other, decision):
    url, mine, theirs, data = branches(source, other)
    preview = request(other, data, preview=True).json()
    (item,) = preview["conflicts"]
    assert item["reason"] == "parallel" and item["current"] == item["incoming"] == 2
    assert item["current_summary"]["count"] == item["incoming_summary"]["count"] == 1
    assert "points" not in item["current_summary"]
    key = item["key"]
    assert request(other, data, preview=True, inspect=key).json()["inspect"] == {"current": mine, "incoming": theirs}
    assert request(other, data, inspect=key).status_code == 422
    assert load(other, data).status_code == 409
    assert request(other, data, choices={key: "random"}).status_code == 422
    assert other.get(url).json() == mine
    versions = f"{A}/sections/{source.sid}/versions/control"
    assert len(other.get(versions).json()) == 2  # просмотр и отказы не записали историю
    result = request(other, data, choices={key: decision})
    assert result.status_code == 201 and not result.json()["conflicts"]
    active = other.get(url).json()
    assert active["points"] == (mine if decision == "current" else theirs)["points"]
    assert active["revision"] == (2 if decision == "current" else 3)
    records = other.get(versions).json()
    assert sum(r["active"] for r in records) == 1
    rev2 = [r for r in records if r["revision"] == 2]
    assert len(rev2) == len({r["key"] for r in rev2}) == 2
    rows = [other.get(versions + "/2", params={"key": r["key"]}).json() for r in rev2]
    assert mine in rows and theirs in rows
    if decision == "current":
        assert other.get(versions + "/2").json() == mine
    assert other.get(versions + "/2", params={"key": "0" * 64}).status_code == 404
    assert not request(other, data, preview=True).json()["conflicts"]
    again = load(other, data)
    assert again.status_code == 201 and not again.json()["sections"][0]["marks"]
    assert other.get(url).json() == active and other.get(versions).json() == records


def test_stale_resolution_and_divergent_revisions(source, other):
    url, _, _, data = branches(source, other)
    (item,) = request(other, data, preview=True).json()["conflicts"]
    current = save(other, url, 4, 2)
    assert request(other, data, choices={item["key"]: "incoming"}).status_code == 409
    assert request(other, data, preview=True, inspect=item["key"]).status_code == 409
    (next_item,) = request(other, data, preview=True).json()["conflicts"]
    assert next_item["key"] != item["key"] and next_item["reason"] == "divergent"
    assert other.get(url).json() == current


def test_note_only_does_not_disappear(source, other):
    url = f"{A}/sections/{source.sid}/control"
    incoming = save(source, url, 2, 0)
    assert load(other, export(source)).status_code == 201
    local = other.app.state.sections.save_annotation(source.sid, "control", {"points": incoming["points"], "areas": [], "note": "а" * 1500}, "я" * 400, 1)
    source.app.state.sections.save_annotation(source.sid, "control", {"points": incoming["points"], "areas": [], "note": "б"}, "другой", 1)
    data = export(source)
    (item,) = request(other, data, preview=True).json()["conflicts"]
    assert item["reason"] == "note" and len(item["current_summary"]["author"]) == 100
    assert len(item["current_summary"]["note"]) == 300
    assert request(other, data, preview=True, inspect=item["key"]).json()["inspect"]["current"] == local
    assert request(other, data, choices={item["key"]: "incoming"}).status_code == 201
    assert other.get(url).json()["note"] == "б"


def test_identically_named_history_conflict_stops_import(source, other):
    url = f"{A}/sections/{source.sid}/points"
    save(source, url, 3, 0)
    data = export(source)
    assert load(other, data).status_code == 201
    path = next((other.ws / "annotations" / source.sid / "history").glob("points-*.json"))
    original = path.read_bytes()
    path.write_text("{}", encoding="utf-8")
    response = load(other, data)
    assert response.status_code == 409 and path.read_bytes() != original


@pytest.mark.parametrize("case", ["changed", "local_extra", "local_missing", "log", "input_copy", "config"])
def test_immutable_files_and_attempts(source, other, case):
    history(source, 1)
    job = source.rows[0]["id"]
    root = source.ws / "runs" / job
    (root / "inputs").mkdir()
    (root / "inputs" / "old.json").write_bytes(b"{}")
    (root / "report.html").write_bytes(b"original")
    (root / "config.yaml").write_bytes(b"x: 1\n")
    log = source.ws / "state" / "logs" / f"{job}.1.log"
    log.parent.mkdir(exist_ok=True, parents=True)
    log.write_bytes(b"test")
    data = export(source)
    assert load(other, data).status_code == 201
    local = other.ws / "runs" / job
    path = dict(
        changed=local / "report.html",
        local_extra=local / "extra.csv",
        local_missing=local / "contours.geojson",
        log=other.ws / log.relative_to(source.ws),
        input_copy=local / "inputs" / "old.json",
        config=local / "config.yaml",
    )[case]
    if case == "local_missing":
        path.unlink()
    else:
        path.write_bytes(b"x: 2\n")
    for preview in (True, False):
        response = request(other, data, preview=preview)
        assert response.status_code == 409 and job in response.json()["detail"]
        assert not path.exists() if case == "local_missing" else path.read_bytes() == b"x: 2\n"


def test_clean_paths_and_logs_round_trip(source, other):
    history(source, 1)
    job = source.rows[0]["id"]
    root = source.ws / "runs" / job
    config = root / "config.yaml"
    params = {
        "image": r"D:\work\private person\session\images\sample\original.jpg",
        "atlas": "/home/user/private person/ws/atlas_edits/snapshots/id.json",
        "fields": [{"aux": r"\\machine\share\private folder\file.txt"}],
        "name": "Срез 4",
    }
    config.write_text(yaml.safe_dump(params, allow_unicode=True), encoding="utf-8")
    log = source.ws / "state" / "logs" / f"{job}.1.log"
    log.parent.mkdir(exist_ok=True, parents=True)
    log.write_bytes(b'plain\nFile "/home/user/private person/folder/child.py"\r\nD:\\work\\private\\data\nok')
    old = config.read_bytes(), log.read_bytes()
    data = export(source)
    m = manifest(data)
    assert m["privacy"]["portable_paths"] and m["privacy"]["includes_logs"]
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        cfg = z.read(m["jobs"][0]["path"] + "/config.yaml")
        value = yaml.safe_load(cfg)
        logs = z.read(m["jobs"][0]["log"])
        assert b"private" not in logs + cfg
        assert value["image"] == "images/sample/original.jpg" and value["atlas"] == "atlas_edits/snapshots/id.json"
        assert value["name"] == "Срез 4" and logs.startswith(b"plain\n") and logs.endswith(b"\nok")
        for key, info in m["files"].items():
            payload = z.read(key)
            assert len(payload) == info["size"] and hashlib.sha256(payload).hexdigest() == info["sha256"]
    assert old == (config.read_bytes(), log.read_bytes())
    assert load(other, data).status_code == 201
    assert load(other, data).json()["known_jobs"] == 1
    # Ещё одна локальная установка может хранить исходный, неочищенный вывод 0.0.1.
    local = other.ws / "runs" / job / "config.yaml"
    local.write_bytes(old[0])
    (other.ws / log.relative_to(source.ws)).write_bytes(old[1])
    assert load(other, data).json()["known_jobs"] == 1
    local.write_bytes(old[0] + b"\n")
    assert load(other, data).status_code == 409


def test_config_does_not_change_relative_references(tmp_path):
    p = tmp_path / "config.yaml"
    p.write_bytes(b"image: 'images/x/original.jpg'\nnotes: L5/R\n")
    assert portable(p.name, p) is None


@pytest.mark.parametrize("decision", ["current", "incoming"])
def test_atlas_edits_are_not_chosen_by_clock(source, other, decision):
    endpoint = f"{A}/atlas/L4_M"
    for client, shift in [(source, 1), (other, -1)]:
        d = client.get(endpoint).json()
        d["labels"][0][1] += shift
        response = client.put(endpoint, json={k: d[k] for k in ("lines", "labels", "virtual", "revision")} | {"reviewed": True})
        assert response.status_code == 200
    data = source.get(f"{A}/archive", params={"atlas": True}).content
    (item,) = request(other, data, preview=True).json()["conflicts"]
    assert item["kind"] == "atlas" and item["id"] == "L4_M"
    assert load(other, data).status_code == 409
    expected = (other if decision == "current" else source).get(endpoint).json()["labels"]
    result = request(other, data, choices={item["key"]: decision})
    assert result.status_code == 201 and not result.json()["conflicts"]
    assert other.get(endpoint).json()["labels"] == expected
    assert any((other.ws / "atlas_edits" / "history").glob("L4_M-*.json"))
    assert load(other, data).status_code == 201


def test_conflict_requires_all_choices(source, other):
    url = f"{A}/sections/{source.sid}"
    assert load(other, export(source)).status_code == 201
    for kind in ("control", "points"):
        save(source, f"{url}/{kind}", 1, 0)
        save(other, f"{url}/{kind}", 2, 0)
    data = export(source)
    choices = request(other, data, preview=True).json()["conflicts"]
    assert len(choices) == 2
    assert request(other, data, choices={choices[0]["key"]: "incoming"}).status_code == 409
    assert all(other.get(f"{url}/{k}").json()["points"][0]["x"] == 2 for k in ("control", "points"))
    assert request(other, data, choices={c["key"]: "incoming" if c["kind"] == "points" else "current" for c in choices}).status_code == 201
    assert other.get(url + "/points").json()["points"][0]["x"] == 1
    assert other.get(url + "/control").json()["points"][0]["x"] == 2


def test_common_history_containing_both_peers_is_not_unambiguous(source, other):
    url, mine, _, _ = branches(source, other)
    # В архив попала история двух веток второго номера. Номер 3 может продолжать любую из них.
    peer = next((other.ws / "annotations" / source.sid / "history").glob("control-0002-*.json"))
    assert json.loads(peer.read_text("utf-8")) == mine
    (source.ws / peer.relative_to(other.ws)).write_bytes(peer.read_bytes())
    save(source, url, 5, 2)
    data = export(source)
    (conflict,) = request(other, data, preview=True).json()["conflicts"]
    assert conflict["reason"] == "divergent" and load(other, data).status_code == 409
    assert other.get(url).json() == mine


def test_legacy_record_without_revision(source, other):
    url = f"{A}/sections/{source.sid}/control"
    assert load(other, export(source)).status_code == 201
    path = other.ws / "annotations" / source.sid / "control.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"points": [{"x": 4, "y": 2}], "revision": None}), encoding="utf-8")
    save(source, url, 7, 0)
    data = export(source)
    (item,) = request(other, data, preview=True).json()["conflicts"]
    assert item["current"] is None
    assert request(other, data, choices={item["key"]: "incoming"}).status_code == 201
    versions = f"{A}/sections/{source.sid}/versions/control"
    assert other.get(versions + "/0").json()["points"][0]["x"] == 4
    assert sum(x["active"] for x in other.get(versions).json()) == 1


def test_existing_snapshot_is_not_overwritten(source, other):
    history(source, 1)
    key = source.app.state.atlas.snapshot()
    source.rows[0]["params"]["atlas"] = key
    data = export(source)
    assert load(other, data).status_code == 201
    (other.ws / key).write_bytes(b"other")
    assert load(other, data).status_code == 409
    assert (other.ws / key).read_bytes() == b"other"
