"""Physical distances persist with the series, while map and conclusion stay unchanged."""

import json
import threading
from concurrent.futures import ThreadPoolExecutor

import pytest

from spinalatlas.core import io
from spinalatlas.core.series_research import estimate, observation, prepare
from spinalatlas.tasks.inputs import provenance
from tests.core.test_series import peak
from tests.core.test_series_research import measurements
from tests.system.test_archive import load, other  # noqa: F401
from tests.system.test_frozen import c, ws  # noqa: F401
from tests.system.test_server import png, upload

A = "/api/v1"


@pytest.fixture
def measured(c, ws, tmp_path, monkeypatch):  # noqa: F811
    project = c.post(f"{A}/projects", json=dict(name="Проверка", species="кошка", animal="5", age_group="unknown")).json()
    path = f"{A}/projects/{project['id']}/series"
    ids, records, work = [], [], {}
    for k, (_, m, p, q, g, w) in enumerate(measurements()[:4]):
        s = upload(c, png(tmp_path, f"{k}.png", k), name=f"Плоскость {k}", project=project["id"], stain="myelin", um_per_px=2.0).json()
        ids.append(s["id"])
        job = f"series{k}"
        work[s["id"]] = {"done": {"id": job, "type": "section.myelin", "result": {"level": "T10"}, "finished_at": 1}, "open": 0, "failed": None}
        root = ws / "runs" / job
        root.mkdir()
        record = prepare(m, p, q, g, w, um_per_px=2.0)
        records.append(record)
        params = {"quarter_turns": 0, "um_per_px": 2.0, "specimen": c.app.state.results.specimen(s)}
        io.write_json(
            root / "inputs.json",
            {
                **provenance("section.myelin", params),
                "type": "section.myelin",
                "params": params,
                "files": {"image": {"path": s["image"], "sha256": s["sha256"]}},
            },
        )
        io.write_json(
            root / "contours.geojson",
            {
                "features": [
                    {
                        "properties": {"candidate": "T10_M", "name": "VIII", "side": "right"},
                        "geometry": {"type": "Polygon", "coordinates": [[[0, 0], [1, 0], [1, 1], [0, 0]]]},
                    }
                ]
            },
        )
        io.write_json(
            root / "result.json",
            {
                "level": {"best_segment": "T10", "refused": False, "positions": peak("T10"), "research": {"status": "research_only", "segment": "T9"}},
                "series_evidence": record,
                "candidates": {"T10_M": 1.0},
                "regions": [{"name": "VIII", "area_mm2": 1.0}],
            },
        )

    async def queue(method, path, body=None, params=None):
        if path == "/sections":
            return work
        if path == "/jobs":
            return []
        return {"id": "series0", "type": "section.myelin", "section": ids[0], "state": "done", "params": {}}

    monkeypatch.setattr(c.app.state.queue, "call", queue)
    return c, path, ids, records, ws


def test_reorder_preserves_coordinates_but_stops_conflicting_path(measured):
    client, path, ids, _, workspace = measured
    distances = dict(zip(ids, [0, 3.55555, 10, 17]))
    assert client.put(path, json={"order": ids, "distance_mm": distances}).status_code == 200
    data = client.get(path).json()
    assert data["distance_mm"] == dict(zip(ids, [0.0, round(3.55555, 4), 10.0, 17.0]))
    assert all(r["research"]["status"] == "available" and r["joint"] == "T10" for r in data["rows"])
    assert all("возраст" in " ".join(r["research"]["warnings"]) for r in data["rows"])
    assert client.put(path, json={"order": ids[::-1], "base": 1}).status_code == 200
    after = client.get(path).json()
    assert after["distance_mm"] == data["distance_mm"] and after["revision"] == 2
    assert all("порядок" in r["research"]["reason"] for r in after["rows"])
    assert client.put(path, json={"order": ids, "base": 1, "distance_mm": {}}).status_code == 409
    assert client.put(path, json={"order": ids[1:], "base": 2}).status_code == 200
    assert ids[0] not in client.get(path).json()["distance_mm"]
    assert client.put(path, json={"order": ids, "base": 3, "distance_mm": {}}).status_code == 200
    assert client.get(path).json()["distance_mm"] == {}
    history = next((workspace / "projects").glob("*/history/series-0001.json"))
    assert json.loads(history.read_text("utf8"))["distance_mm"] == data["distance_mm"]


def test_rejected_unmeasured_and_legacy_sections_do_not_fill_gaps(measured):
    client, path, ids, records, workspace = measured
    assert client.put(path, json={"order": ids, "distance_mm": dict(zip(ids, [0.0, 2.0, 13.0, 18.0]))}).status_code == 200
    assert client.put(f"{A}/sections/{ids[0]}/conclusion", json={"job": "series0", "level": "T10"}).status_code == 200

    # A previous refusal remains excluded, even if a copy of the profile is present.
    def patch(i, mode):
        file = workspace / "runs" / f"series{i}" / "result.json"
        data = json.loads(file.read_text("utf8"))
        if mode == "legacy":
            data.pop("series_evidence")
            data["level"].pop("research")
        elif mode == "bad":
            data["series_evidence"]["learned"] = [0.0] * 33
        else:
            data["level"]["refused"] = True
        io.write_json(file, data)

    patch(1, "refused")
    patch(2, "legacy")
    rows = client.get(path).json()["rows"]
    assert rows[0]["accepted"] == "T10" and rows[0]["joint"] == "T10"
    assert rows[1]["refused"] and rows[1]["research"]["status"] == "unavailable" and not rows[1]["joint"]
    assert rows[2]["joint"] == "T10" and rows[2]["research"]["status"] == "unavailable"
    expected = estimate([0.0, 18.0], [observation(records[i]) for i in [0, 3]])
    for r, e in zip([rows[0], rows[3]], expected):
        assert all(r["research"][k] == e[k] for k in ["primary", "sparse", "multi", "support"])
        assert any("только срезы" in msg for msg in r["research"]["warnings"])
    patch(3, "bad")
    rows = client.get(path).json()["rows"]
    assert "минимум два" in rows[0]["research"]["reason"] and rows[0]["accepted"] == "T10"
    assert rows[3]["research"]["status"] == "unavailable" and rows[3]["joint"] == "T10"


def test_invalid_coordinates_and_missing_rows(measured):
    client, path, ids, _, _ = measured
    a, b, _, d = ids
    for invalid in [{"other": 1.0}, {a: -1}, {a: 1, b: 1}, {a: 2, b: 1}, {a: 1, b: 1.00001}, {a: True}, {a: "12"}]:
        assert client.put(path, json={"order": ids, "distance_mm": invalid}).status_code == 422
    assert client.put(path, json={"order": ids, "distance_mm": {a: 0.0, d: 15.0}}).status_code == 200
    rows = client.get(path).json()["rows"]
    assert [r["research"]["status"] for r in rows] == ["available", "unavailable", "unavailable", "available"]
    assert all(r["joint"] == "T10" for r in rows)


def test_legacy_series_and_reused_section_id(measured):
    client, path, ids, _, workspace = measured
    series = workspace / "projects" / path.split("/")[-2] / "series.json"
    original = {"order": ids, "revision": 4}
    io.write_json(series, original)
    legacy = client.get(path).json()
    assert legacy["revision"] == 4 and legacy["distance_mm"] == {}
    assert all(r["joint"] == "T10" and r["research"]["status"] == "unavailable" for r in legacy["rows"])
    assert json.loads(series.read_text("utf8")) == original
    coords = dict(zip(ids, [0, 3, 10, 14]))
    assert client.put(path, json={"base": 4, "order": ids, "distance_mm": coords}).status_code == 200
    data = json.loads(series.read_text("utf8"))
    data["distance_uids"][ids[0]] = "earlier-section-with-reused-slug"
    io.write_json(series, data)
    current = client.get(path).json()
    assert ids[0] not in current["distance_mm"]
    assert current["rows"][0]["research"]["status"] == "unavailable"
    assert all(r["research"]["status"] == "available" for r in current["rows"][1:])
    data["distance_mm"][ids[1]] = 10**400
    io.write_json(series, data)
    assert client.get(path).status_code == 422


def test_concurrent_updates_keep_order_and_measurements_together(measured):
    client, path, ids, _, _ = measured
    ready = threading.Barrier(2)

    def update(order):
        body = {"order": order, "distance_mm": dict(zip(order, [0, 2, 8, 15])), "base": 0}
        ready.wait(timeout=10)
        return client.put(path, json=body).status_code, body

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = dict(pool.map(update, (ids, ids[::-1])))
    assert set(results) == {200, 409}
    saved = client.get(path).json()
    assert saved["revision"] == 1
    assert [r["section"] for r in saved["rows"]] == results[200]["order"]
    assert saved["distance_mm"] == results[200]["distance_mm"]


def test_archive_rebinds_measurements_by_section_uid(measured, other, tmp_path):  # noqa: F811
    client, path, ids, _, _ = measured
    query = {"project": path.split("/")[-2]}
    assert client.put(path, json={"order": ids, "distance_mm": {ids[0]: 1.25, ids[2]: 24.5}}).status_code == 200
    export = client.get(f"{A}/archive", params=query)
    assert export.status_code == 200, export.text[:180]
    assert upload(other, png(tmp_path, "collision.png", 42), name="Плоскость 0").json()["id"] == ids[0]
    response = load(other, export.content)
    assert response.status_code == 201, response.text[:300]
    pid = response.json()["projects"][0]["id"]
    target = f"{A}/projects/{pid}/series"
    moved = other.get(target).json()
    new = [r["section"] for r in moved["rows"]]
    assert new[0] != ids[0] and moved["distance_mm"] == {new[0]: 1.25, new[2]: 24.5}
    assert other.put(target, json={"order": new, "base": 1, "distance_mm": {new[2]: 20.0}}).status_code == 200
    again = load(other, export.content).json()
    assert any("местные расстояния" in message for message in again["notes"])
    assert other.get(target).json()["distance_mm"] == {new[2]: 20.0}
