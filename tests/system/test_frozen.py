"""История разметки, замороженные входы, метка «Устарел» и точный повтор расчёта."""
import json
import random
import sqlite3
import threading

import cv2
import numpy as np
import pytest
from fastapi.testclient import TestClient

from spinalatlas.core import io, segment, synthetic
from spinalatlas.core.paths import RESOURCES, init_workspace
from spinalatlas.orchestrator import secrets as tok
from spinalatlas.orchestrator.store import Queue
from spinalatlas.server.app import create_app
from spinalatlas.service.settings import Settings
from spinalatlas.tasks.builtin import CONTOUR
from spinalatlas.worker.agent import Agent
from tests.system.test_server import png, upload
from tests.system.test_worker import Server, wait

A = "/api/v1"


@pytest.fixture
def ws(tmp_path):
    return init_workspace(tmp_path / "Рабочее пространство")


@pytest.fixture
def c(ws):
    with TestClient(create_app(ws, Settings(orchestrator_port=1))) as c:
        yield c


@pytest.fixture
def live(ws, monkeypatch):
    """Сервер, очередь и вычислитель вместе."""
    monkeypatch.setattr("spinalatlas.worker.agent.capabilities", lambda: ([], {}))
    monkeypatch.setattr("spinalatlas.worker.agent.POLL_S", 0.3)
    s = Server(ws)
    a = Agent(s.url, tok.internal_token(ws), ws / "state" / "worker", ws, "тест", 3, False)
    t = threading.Thread(target=a.run, daemon=True)
    t.start()
    with TestClient(create_app(ws, Settings(orchestrator_port=s.port))) as c:
        yield c
    a.stop()
    t.join(20)
    s.stop()


def ring_of(img):
    s = segment.myelin(img)
    q = max(cv2.findContours(s["gm"], cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)[0], key=cv2.contourArea)[:, 0]
    return (q[::4] / s["scale"]).round(1).tolist()


def finished(c, job_id):
    j = wait(lambda: (q := c.get(f"{A}/jobs/{job_id}").json())["state"] in ("done", "failed") and q, 90)
    assert j["state"] == "done", j["error"]
    return j


def test_every_saved_version_is_kept(c, ws, tmp_path):
    s = upload(c, png(tmp_path)).json()["id"]
    old = {"xy": [[1, 1], [50, 1], [50, 40]], "quarter_turns": 0, "author": "прежняя сборка"}  # файл без номера, как раньше
    (ws / "annotations" / s).mkdir(parents=True)
    (ws / "annotations" / s / "gray.json").write_text(json.dumps(old, ensure_ascii=False), encoding="utf-8")
    for n in range(3):
        r = c.put(f"{A}/sections/{s}/gray", json={"xy": [[n, 1], [50, 1], [50, 40]], "base": n})
        assert r.status_code == 200 and r.json()["revision"] == n + 1
    assert c.put(f"{A}/sections/{s}/gray", json={"xy": [[0, 1], [50, 1], [50, 40]], "base": 1}).status_code == 409
    v = c.get(f"{A}/sections/{s}/versions/gray").json()
    assert [q["revision"] for q in v] == [3, 2, 1, 0] and v[-1]["author"] == "прежняя сборка" and v[0]["count"] == 3
    assert c.get(f"{A}/sections/{s}/versions/gray/0").json()["xy"] == old["xy"]
    assert c.get(f"{A}/sections/{s}/versions/gray/9").status_code == 404 and c.get(f"{A}/sections/{s}/versions/points").json() == []


def test_contour_turns_together_with_the_picture(c, tmp_path):
    s = upload(c, png(tmp_path)).json()  # 90 × 60
    xy = [[10, 5], [80, 5], [80, 50]]
    c.put(f"{A}/sections/{s['id']}/gray", json={"xy": xy})
    meta = {k: s[k] for k in ("name", "stain", "um_per_px", "segment", "note")}
    for turns in (1, 2, 3, 0):
        assert c.put(f"{A}/sections/{s['id']}", json={**meta, "quarter_turns": turns}).status_code == 200
        g = c.get(f"{A}/sections/{s['id']}/gray").json()
        assert g["quarter_turns"] == turns and g["note"]
        # точка снимка остаётся той же точкой
        mark = np.zeros((60, 90), np.uint8)
        mark[5, 10] = 1
        y, x = np.argwhere(np.rot90(mark, turns))[0]
        assert g["xy"][0] == [x, y]
    assert g["xy"] == xy and g["revision"] == 5


def cat(c):
    return c.post(A + "/projects", json={"name": "Кошка", "species": "кошка"}).json()["id"]


def test_repeat_is_exact_after_any_edits(live, ws):
    """Серия случайных правок контура, атласа и масштаба: повтор каждого прежнего расчёта совпадает до байта."""
    c, rnd = live, random.Random(4)
    img = synthetic.section("L4_M", "myelin", 3)[0]
    io.imwrite(ws / "a.png", img)
    s = upload(c, ws / "a.png", stain="myelin", project=cat(c)).json()
    sid, ring = s["id"], ring_of(img)
    meta = {k: s[k] for k in ("name", "stain", "segment", "quarter_turns", "note")}
    go = lambda: c.post(f"{A}/sections/{sid}/process", json={"pipeline": "myelin", "params": {"candidates": 1}}).json()[0]["id"]
    first = finished(c, go())
    got = c.get(f"{A}/jobs/{first['id']}/inputs").json()
    assert got["stale"] == [] and got["repeat"] is None
    assert got["recorded"]["files"]["image"]["sha256"] == s["sha256"] and "gray" not in got["recorded"]["files"]
    pid = c.get(f"{A}/jobs/{first['id']}/files/result.json").json()["candidates"][0]

    c.put(f"{A}/sections/{sid}/gray", json={"xy": [[x + rnd.uniform(-3, 3), y + rnd.uniform(-3, 3)] for x, y in ring]})
    c.put(f"{A}/sections/{sid}", json={**meta, "um_per_px": 4.0})
    second = finished(c, go())
    old = c.get(f"{A}/jobs/{first['id']}/inputs").json()["stale"]
    assert {q["what"] for q in old} == {"um_per_px", "gray"}

    # правка атласа в позиции, из которой построена карта, и ещё одна версия контура
    regs = json.loads((RESOURCES / "atlas" / "regions" / f"{pid}.geojson").read_text(encoding="utf-8"))
    regs["features"] = [f for f in regs["features"] if f["properties"]["name"] != "II"]
    (ws / "atlas_edits" / "regions").mkdir(exist_ok=True)
    (ws / "atlas_edits" / "regions" / f"{pid}.geojson").write_text(json.dumps(regs), encoding="utf-8")
    c.put(f"{A}/sections/{sid}/gray", json={"xy": ring, "base": 1})
    stale = c.get(f"{A}/jobs/{second['id']}/inputs").json()["stale"]
    assert {q["what"] for q in stale} == {"gray", "atlas"} and next(q for q in stale if q["what"] == "atlas")["positions"] == [pid]
    p = c.get(f"{A}/projects/{s['project']}").json()
    assert p["counts"]["stale"] == 1 and p["sections"][0]["work"]["done"]["id"] == second["id"]

    again = [c.post(f"{A}/jobs/{j['id']}/repeat").json() for j in (first, second)]
    assert again[0]["params"]["measure"] == "iou_stretch"  # какой мерой считали, узнаётся из результата, а не из нынешнего умолчания
    assert again[0]["params"]["contour"] == CONTOUR
    third = go()
    for j, r in zip((first, second), again):
        finished(c, r["id"])
        q = c.get(f"{A}/jobs/{r['id']}/inputs").json()
        assert q["repeat_of"] == j["id"] and q["repeat"]["same"] and q["repeat"]["numbers"], q["repeat"]["files"]
    finished(c, third)
    made = ws / "runs" / first["id"] / "result.json"  # расчёт прежней сборки: про контуры в нём ничего не сказано
    made.write_text(json.dumps({k: v for k, v in json.loads(made.read_text(encoding="utf-8")).items() if k != "contour"}), encoding="utf-8")
    assert c.post(f"{A}/jobs/{first['id']}/repeat").json()["params"]["contour"] == "rules"
    d = c.get(f"{A}/compare/{second['id']}/{third}").json()
    assert not d["numbers"] and d["inputs"] == ["atlas", "gray"] and d["params"] == []
    assert next(q for q in d["regions"] if q["name"] == "II")["b"] is None
    assert c.get(f"{A}/projects/{s['project']}").json()["sections"][0]["work"]["done"]["id"] == third  # повтор не подменяет последний расчёт
    assert c.delete(f"{A}/jobs/{first['id']}").status_code == 409  # на нём держится повтор


def test_waiting_job_keeps_the_inputs_of_the_moment(c, ws, tmp_path, monkeypatch):
    """Расчёт стоит в очереди, а контур уже исправили: в расчёт идёт тот, что был при постановке."""
    sent = []

    async def queue(method, path, body=None, params=None):
        sent.append(body)
        return []
    monkeypatch.setattr(c.app.state.queue, "call", queue)
    s = upload(c, png(tmp_path), stain="myelin").json()["id"]
    c.put(f"{A}/sections/{s}/gray", json={"xy": [[1, 1], [50, 1], [50, 40]]})
    c.post(f"{A}/sections/{s}/process", json={"pipeline": "myelin"})
    c.put(f"{A}/sections/{s}/gray", json={"xy": [[9, 9], [50, 1], [50, 40]], "base": 1})
    p = sent[-1]["items"][0]["params"]
    assert json.loads((ws / p["gray"]).read_text(encoding="utf-8"))["xy"][0] == [1, 1]
    assert json.loads((ws / p["atlas"]).read_text(encoding="utf-8")) == {}


def test_queue_of_the_previous_build_opens(ws):
    q = Queue(ws)
    i = q.submit([{"type": "system.selftest", "params": {"seconds": 0}}], "кто-то")[0]["id"]
    q.close()
    db = sqlite3.connect(ws / "state" / "queue.sqlite")
    db.execute("ALTER TABLE jobs DROP COLUMN extra")
    db.commit()
    db.close()
    q = Queue(ws)
    assert q.job(i)["extra"] == {} and q.by_section() == {}
    assert q.submit([{"type": "system.selftest", "params": {"seconds": 0}, "extra": {"repeat_of": i}}], "кто-то")[0]["extra"] == {"repeat_of": i}
    q.close()


def test_wrong_answer_is_fixed_step_by_step(live, ws):
    """Режим А целиком: программа подсказала поворот, человек поправил его, контур и уровень, карта пересчитана."""
    c = live
    img = synthetic.section("L4_M", "myelin", 3)[0]
    io.imwrite(ws / "a.png", np.ascontiguousarray(np.rot90(img, -2)))
    s = upload(c, ws / "a.png", stain="myelin", project=cat(c)).json()
    sid = s["id"]
    bad = finished(c, c.post(f"{A}/sections/{sid}/process", json={"pipeline": "myelin", "params": {"candidates": 2}}).json()[0]["id"])
    m = c.get(f"{A}/jobs/{bad['id']}/map").json()
    assert m["turn_hint"] == 2 and bad["result"]["turn_hint"] == 2
    meta = {k: s[k] for k in ("name", "stain", "um_per_px", "segment", "note")}
    c.put(f"{A}/sections/{sid}", json={**meta, "quarter_turns": 2})
    f = c.get(f"{A}/sections/{sid}/contour").json()
    assert 10 < len(f["xy"]) < 400 and len(f["cord"]) > 10 and f["quarter_turns"] == 2
    x, y = f["canal"]
    assert c.put(f"{A}/sections/{sid}/gray", json={"xy": f["xy"], "canal": [x + 2, y], "quarter_turns": 2}).status_code == 200
    r = c.post(f"{A}/jobs/{bad['id']}/again", json={"params": {"level_from": "L3", "level_to": "L5"}}).json()
    good = finished(c, r["id"])
    m = c.get(f"{A}/jobs/{good['id']}/map").json()
    assert good["params"]["candidates"] == 2 and good["extra"] == {"after": bad["id"]}  # прочие параметры прежние
    assert m["level"]["best_segment"] == "L4" and m["level"]["limit"] == ["L3", "L5"] and m["turn_hint"] is None
    assert m["origin"] == {"cord": "image", "gray": "manual", "canal": "manual"} and m["quarter_turns"] == 2
    assert {q["id"] for q in m["candidates"]} == set(m["regions"]) and m["width"] == img.shape[1]
    png_ = c.get(f"{A}/jobs/{good['id']}/doubt.png?limit=0.9")
    assert png_.headers["content-type"] == "image/png" and cv2.imdecode(np.frombuffer(png_.content, np.uint8), -1).shape[2] == 4
    assert c.post(f"{A}/jobs/{bad['id']}/again", json={"params": {"gray": "x"}}).status_code == 422
    assert c.post(f"{A}/jobs/{bad['id']}/again", json={"params": {"position": "Z9_M"}}).status_code == 422


def test_neurons_marked_by_hand_replace_the_found(live, ws):
    c = live
    img, truth = synthetic.section("L5_M", "neun", 11)
    io.imwrite(ws / "n.png", img)
    sid = upload(c, ws / "n.png", project=cat(c), stain="neun", um_per_px=4.0, quarter_turns=1).json()["id"]
    assert c.get(f"{A}/sections/{sid}/contour").status_code == 409  # клеток ещё нет
    pts = [{"x": q["x"], "y": q["y"], "sure": True} for q in truth["neurons"]]
    c.put(f"{A}/sections/{sid}/points", json={"points": pts})
    assert len(c.get(f"{A}/sections/{sid}/contour").json()["xy"]) > 10
    j = finished(c, c.post(f"{A}/sections/{sid}/process", json={"pipeline": "neurons-from-points"}).json()[0]["id"])
    m = c.get(f"{A}/jobs/{j['id']}/map").json()
    assert m["count"] == len(pts) == len(m["neurons"]) and m["width"] == img.shape[0]
    x, y = pts[0]["x"], pts[0]["y"]
    assert m["neurons"][0]["at"] == pytest.approx([y, img.shape[1] - 1 - x], abs=0.2)
    c.put(f"{A}/sections/{sid}/points", json={"points": pts[:-5], "base": 1})
    assert [q["what"] for q in c.get(f"{A}/jobs/{j['id']}/inputs").json()["stale"]] == ["points"]
    k = finished(c, c.post(f"{A}/jobs/{j['id']}/again", json={}).json()["id"])
    assert k["result"]["neurons"] == len(pts) - 5
    assert c.post(f"{A}/jobs/{j['id']}/again", json={"source": "cells"}).status_code == 409


@pytest.mark.parametrize("stain", ["myelin", "neun"])
def test_borders_moved_on_the_section(live, ws, stain):
    """Режим Б целиком: сдвинули границу — изменились площади и нейроны, повтор совпал, правку можно перенести на новую карту."""
    c = live
    img, truth = synthetic.section("L5_M", stain, 11)
    io.imwrite(ws / "a.png", img)
    s = upload(c, ws / "a.png", project=cat(c), stain=stain, um_per_px=4.0).json()
    sid = s["id"]
    if stain == "neun":
        c.put(f"{A}/sections/{sid}/points", json={"points": [{"x": q["x"], "y": q["y"]} for q in truth["neurons"]]})
    first = finished(c, c.post(f"{A}/sections/{sid}/process", json={"pipeline": "myelin" if stain == "myelin" else "neurons-from-points", "params": {"candidates": 2}}).json()[0]["id"])
    url = f"{A}/jobs/{first['id']}/borders"
    d = c.get(url).json()
    assert d["problems"] == [] and not d["changed"] and d["revision"] == 0 and d["other"] is None
    assert c.put(f"{url}?compute=true", json={"lines": d["lines"], "labels": d["labels"]}).status_code == 422  # ничего не изменено
    # граница между V и VI: сдвинуть вниз там, где она самая длинная
    longest = max((i for i, q in enumerate(d["lines"]) if len(q) > 3 and q[0] != q[-1]), key=lambda i: abs(d["lines"][i][0][0] - d["lines"][i][-1][0]))
    lines = [q if i != longest else [[x, y + 10 * np.sin(np.pi * k / (len(q) - 1))] for k, (x, y) in enumerate(q)] for i, q in enumerate(d["lines"])]
    r = c.post(f"{url}/check", json={"lines": lines, "labels": d["labels"]}).json()
    assert r["problems"] == [] and r["changed"] and r["manual_share"] > 0
    assert c.post(f"{url}/check", json={"lines": lines, "labels": [["Ы", 1, 1]]}).status_code == 422
    out = c.put(f"{url}?compute=true", json={"lines": lines, "labels": d["labels"], "note": "по ходу волокон"}).json()
    b = finished(c, out["job"]["id"])
    m, was = c.get(f"{A}/jobs/{b['id']}/map").json(), c.get(f"{A}/jobs/{first['id']}/map").json()
    assert m["manual"]["share"] > 0 and m["manual"]["note"] == "по ходу волокон" and len(m["hand"]) == 1 and m["level"] == was["level"]
    assert m["gray_mm2"] == pytest.approx(was["gray_mm2"])
    measured = sum(q["area"] for q in m["table"])
    if stain == "neun":
        from shapely.geometry import shape
        from shapely.ops import unary_union

        fs = c.get(f"{A}/jobs/{b['id']}/files/contours.geojson").json()["features"]
        gm = next(shape(f["geometry"]) for f in fs if f["properties"]["name"] == "gray_matter")
        labeled = unary_union([shape(f["geometry"]) for f in fs if f["properties"].get("candidate") == m["measurement_position"] and f["properties"]["name"] != "?"])
        assert measured == pytest.approx(labeled.area / gm.area)
        assert m["unassigned_area_share"] == pytest.approx(gm.difference(labeled).area / gm.area)
        assert measured + m["unassigned_area_share"] == pytest.approx(1)
        assert m["cell_source"] == "points" and m["assigned"] + m["unassigned"] + m["outside"] == m["count"]
    else:
        assert measured == pytest.approx(1, abs=0.01)
    assert sum(q["manual"] for q in m["table"]) >= 2
    if stain == "neun":
        assert m["count"] == was["count"] and [q["region"] for q in m["neurons"]] != [q["region"] for q in was["neurons"]]
        t = next(q for q in m["table"] if q["neurons"])
        assert t["density_per_mm2"] == pytest.approx(t["neurons"] / t["area_mm2"])
    assert "Границы правил человек" in c.get(f"{A}/jobs/{b['id']}/files/report.html").text
    again = finished(c, c.post(f"{A}/jobs/{b['id']}/repeat").json()["id"])
    assert c.get(f"{A}/jobs/{again['id']}/inputs").json()["repeat"]["same"]
    # масштаб уточнили: карта с правкой пересчитывается сразу, без новой карты программы
    meta = {k: s[k] for k in ("name", "stain", "segment", "quarter_turns", "note")}
    c.put(f"{A}/sections/{sid}", json={**meta, "um_per_px": 2.0})
    assert [q["what"] for q in c.get(f"{A}/jobs/{b['id']}/inputs").json()["stale"]] == ["um_per_px"]
    k = finished(c, c.post(f"{A}/jobs/{b['id']}/again", json={}).json()["id"])
    assert k["type"] == "section.borders" and c.get(f"{A}/jobs/{k['id']}/map").json()["gray_mm2"] == pytest.approx(was["gray_mm2"] / 4)
    # повернули срез: нужна новая карта, прежняя правка предлагается к переносу и поворачивается вместе со снимком
    c.put(f"{A}/sections/{sid}", json={**meta, "um_per_px": 2.0, "quarter_turns": 2})
    n = finished(c, c.post(f"{A}/jobs/{k['id']}/again", json={"params": {"candidates": 1}}).json()["id"])
    assert n["type"] == first["type"]
    e = c.get(f"{A}/jobs/{n['id']}/borders").json()
    assert e["other"] and not e["changed"] and e["other"]["lines"][longest][0] == pytest.approx([img.shape[1] - 1 - lines[longest][0][0], img.shape[0] - 1 - lines[longest][0][1]], abs=0.1)
    assert [v["revision"] for v in c.get(f"{A}/sections/{sid}/versions/borders").json()] == [1]


def test_accepted_result_is_kept_and_counted(live, ws):
    """Заключение: принят один расчёт, уровень назвал человек; принятое нельзя удалить, пока заключение не отозвано."""
    c = live
    io.imwrite(ws / "a.png", synthetic.section("L4_M", "myelin", 3)[0])
    pid = c.post(A + "/projects", json={"name": "Проект", "species": "кошка"}).json()["id"]
    s = upload(c, ws / "a.png", stain="myelin", um_per_px=4.0, project=pid).json()
    sid, url = s["id"], f"{A}/sections/{s['id']}/conclusion"
    j = finished(c, c.post(f"{A}/sections/{sid}/process", json={"pipeline": "myelin", "params": {"candidates": 1}}).json()[0]["id"])
    assert s["conclusion"] is None and c.put(url, json={"job": j["id"]}).status_code == 422 and c.put(url, json={"job": "нет", "level": "L4"}).status_code == 404
    assert c.put(url, json={"job": j["id"], "level": "Z1"}).status_code == 422
    assert c.put(url, json={"job": j["id"], "level": "L5", "note": "по протоколу"}).status_code == 409
    j = finished(c, c.post(f"{A}/jobs/{j['id']}/again", json={"params": {"level_from": "L5", "level_to": "L5"}}).json()["id"])
    assert c.put(url, json={"job": j["id"], "level": "L5", "note": "по протоколу"}).json()["revision"] == 1
    p = c.get(f"{A}/projects/{s['project']}").json()
    assert p["counts"]["accepted"] == 1 and p["sections"][0]["conclusion"]["level"] == "L5" and p["sections"][0]["conclusion"]["stale"] == []
    assert c.delete(f"{A}/jobs/{j['id']}").status_code == 409
    svg = c.get(f"{A}/jobs/{j['id']}/figure.svg?width_mm=85&lang=en")
    assert svg.headers["content-type"].startswith("image/svg+xml") and "Level L5" in svg.text and "script" not in svg.text
    assert c.put(url, json={"base": 1}).status_code == 200  # отозвано
    assert c.get(f"{A}/sections/{sid}").json()["conclusion"] is None and c.delete(f"{A}/jobs/{j['id']}").status_code == 204
    assert [v["revision"] for v in c.get(f"{A}/sections/{sid}/versions/conclusion").json()] == [2, 1]


def test_own_areas_show_how_good_the_search_is(c, ws, tmp_path, monkeypatch):
    img, truth = synthetic.section("L5_M", "neun", 11)
    io.imwrite(tmp_path / "n.png", img)
    sid = upload(c, tmp_path / "n.png", stain="neun").json()["id"]
    lab = np.zeros(img.shape[:2], np.int32)
    for n, q in enumerate(truth["neurons"][5:], 1):  # пять нейронов программа пропустила
        lab[round(q["y"]), round(q["x"])] = n
    (ws / "runs" / "abc").mkdir(parents=True)
    s = c.app.state.sections.get(sid)
    io.write_json(ws / "runs" / "abc" / "inputs.json", {"params": {"specimen": c.app.state.results.specimen(s)}, "type": "cells.segment",
                                                        "files": {"image": {"path": s["image"], "sha256": s["sha256"]}}})
    np.savez_compressed(ws / "runs" / "abc" / "cells.npz", labels=lab, source=np.zeros(len(truth["neurons"]), np.uint8))

    async def queue(method, path, body=None, params=None):
        return [{"id": "abc", "seq": 7, "result": {"cells": 1}}]
    monkeypatch.setattr(c.app.state.queue, "call", queue)
    url = f"{A}/sections/{sid}"
    assert c.get(f"{url}/score").status_code == 409
    whole = {"name": "весь", "x": 0, "y": 0, "width": img.shape[1], "height": img.shape[0]}
    pts = [{"x": q["x"], "y": q["y"]} for q in truth["neurons"]]
    c.put(f"{url}/control", json={"points": pts, "areas": [whole]})
    r = c.get(f"{url}/score").json()
    lost = len(truth["neurons"]) - len(np.unique(lab)) + 1  # пять пропущенных и те, что нарисованы в одном пикселе
    assert r["total"]["fn"] == lost >= 5 and r["total"]["fp"] == 0 and len(r["missed"]) == lost and r["total"]["precision"] == 1
    d = c.get(url).json()
    assert d["has_control"] and not d["has_points"]
    # участки прежних сборок лежат вместе с точками: читаются как разметка для оценки, а не как нейроны среза
    other = upload(c, png(tmp_path, "b.png", 5), stain="neun").json()["id"]
    c.put(f"{A}/sections/{other}/points", json={"points": [{"x": 1, "y": 1}], "areas": [whole]})
    assert c.get(f"{A}/sections/{other}/control").json()["revision"] == 0 and c.get(f"{A}/sections/{other}").json()["has_control"]


def test_age_of_the_animal_reaches_the_computation(live, ws):
    """Возраст из проекта идёт в расчёт сам, его смена делает карту устаревшей. В проекте без возраста его выбирают для одного расчёта."""
    c = live
    io.imwrite(ws / "a.png", synthetic.section("L4_M", "myelin", 3)[0])
    p = c.post(f"{A}/projects", json={"name": "Кошка 7", "species": "Кошка", "age_group": "young"}).json()
    sid = upload(c, ws / "a.png", stain="myelin", project=p["id"]).json()["id"]
    assert c.get(f"{A}/sections/{sid}").json()["age_group"] == "young"
    go = lambda **params: finished(c, c.post(f"{A}/sections/{sid}/process", json={"pipeline": "myelin", "params": {"candidates": 1, **params}}).json()[0]["id"])
    stale = lambda j: c.get(f"{A}/jobs/{j['id']}/inputs").json()["stale"]
    first = go(age_group="adult")  # возраст из проекта главнее
    assert first["params"]["age_group"] == "young" and stale(first) == []
    assert c.get(f"{A}/jobs/{first['id']}/map").json()["level"]["age"]["seems"] == "adult"  # срез нарисован по атласу взрослой кошки

    c.put(f"{A}/projects/{p['id']}", json={"name": "Кошка 7", "species": "Кошка", "age_group": "adult"})
    assert stale(first) == [{"what": "age_group", "was": "young", "now": "adult"}] and c.get(f"{A}/projects/{p['id']}").json()["counts"]["stale"] == 1
    second = finished(c, c.post(f"{A}/jobs/{first['id']}/again", json={}).json()["id"])
    age = c.get(f"{A}/jobs/{second['id']}/map").json()["level"]["age"]
    assert second["params"]["age_group"] == "adult" and stale(second) == [] and age["group"] == "adult" and "seems" not in age

    c.put(f"{A}/projects/{p['id']}", json={"name": "Кошка 7", "species": "Кошка", "age_group": "unknown"})
    third = finished(c, c.post(f"{A}/jobs/{second['id']}/again", json={"params": {"age_group": "young"}}).json()["id"])
    assert third["params"]["age_group"] == "young" and stale(third) == [] and stale(second) == [{"what": "age_group", "was": "adult", "now": "unknown"}]
    assert finished(c, c.post(f"{A}/jobs/{third['id']}/again", json={"params": {"age_group": None}}).json()["id"])["params"]["age_group"] is None

    c.put(f"{A}/projects/{p['id']}", json={"name": "Кошка 7", "species": "крыса", "age_group": "young"})  # поправка измерена только на кошках
    assert go()["params"]["age_group"] is None
    forms = {q["name"]: q["params"]["properties"] for q in c.get(f"{A}/pipelines").json()}
    assert all("age_group" not in q for q in forms.values())


def test_age_is_asked_only_about_one_animal(c, tmp_path):
    s = upload(c, png(tmp_path, "a.png", 1)).json()
    assert c.get(f"{A}/projects/{s['project']}").json()["age_group"] == "unknown"  # «Без животного»: там могут лежать срезы разных
    s = upload(c, png(tmp_path, "b.png", 2), animal="12").json()
    assert c.get(f"{A}/projects/{s['project']}").json()["age_group"] == ""
    assert c.post(f"{A}/projects", json={"name": "Х", "age_group": "старая"}).status_code == 422
