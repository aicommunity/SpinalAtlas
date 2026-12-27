"""Источники знаний: встроенная карта мотонейронов, загрузка файла, права и наложение на готовую карту. Источник пулов здесь придуман: настоящие закрыты."""
import io as stdio
import json
import zipfile

import numpy as np
from shapely.geometry import Polygon
from shapely.ops import unary_union

from spinalatlas.core import io, regions, synthetic
from spinalatlas.server.sources import BUILTIN, Source
from tests.system.test_frozen import A, c, finished, live, ws  # noqa: F401
from tests.system.test_server import upload

CHAT = "veshchitskii2022-chat"


def made(position="L6_M", **more):
    nine = max((r["polygon"] for r in regions.load(position) if r["name"] == "IX"), key=lambda p: p.area)
    ring = np.round(np.array(nine.simplify(0.02).exterior.coords), 3).tolist()
    at = [round(v, 3) for v in nine.representative_point().coords[0]]
    return {"format": "spinalatlas-source", "schema": 1, "id": "made-up", "title": "Придуманные пулы", "source": "нет", "rights": "можно всё", "species": "кошка", "atlas": "veshchitskii2022", "age": "adult",
            "groups": {"I": {"title": "первая", "color": "#112233"}}, "muscles": {"m. ficta": "придуманная"},
            "positions": {position: {"pools": [{"muscle": "m. ficta", "group": "I", "cells": 7, "at": at, "rings": [ring]}], "groups": [{"group": "I", "cells": 7, "rings": [ring]}], "regions": [{"name": "IX", "ring": ring}]}}, **more}


def spread(position="L6_M"):
    """Тот же источник, но с разбросом между животными: ядро меньше, вокруг него полная область, и доля животных."""
    d = made(position, id="made-spread", title="Пулы с разбросом")
    p = d["positions"][position]["pools"][0]
    ring = Polygon(p["rings"][0])
    p |= {"wide": p["rings"], "rings": [np.round(np.array(ring.buffer(-0.06).exterior.coords), 3).tolist()], "chance": 0.68}
    return d


def send(c, data, name="источник.json"):  # noqa: F811
    return c.post(f"{A}/sources", files={"file": (name, data if isinstance(data, bytes) else json.dumps(data).encode(), "application/json")})


def loaded(c):  # noqa: F811
    return [s for s in c.get(f"{A}/sources").json() if not s["builtin"]]


def test_source_is_checked_and_replaced(c, ws):  # noqa: F811
    assert loaded(c) == []
    r = send(c, made())
    assert r.status_code == 201 and r.json()["pools"] and r.json()["regions"] and r.json()["positions"] == ["L6_M"]
    assert send(c, made(title="Новое имя")).status_code == 201 and [s["title"] for s in loaded(c)] == ["Новое имя"]
    for bad, why in ((b"\x00\x01", "не файл источника"), ({"format": "x"}, "не файл источника"), (made(atlas="rat"), "другого атласа"), (made(id="../../x"), "ошибка: id"), (made(rights=""), "ошибка: rights")):
        r = send(c, bad)
        assert r.status_code == 422 and why in r.json()["detail"], r.text
    assert send(c, {**made(), "positions": {"L9_M": {}}}).status_code == 422
    assert c.delete(f"{A}/sources/made-up").status_code == 204 and c.delete(f"{A}/sources/made-up").status_code == 404 and not list((ws / "sources").glob("*"))


def test_motoneuron_map_comes_with_the_program(c, ws):  # noqa: F811
    """Встроенный источник читается той же проверкой, что и загруженный; заменить или удалить его нельзя."""
    every = [json.loads(p.read_text(encoding="utf-8")) for p in BUILTIN.glob("*.json")]
    assert [Source.model_validate(d).id for d in every] == [CHAT]
    s = next(s for s in c.get(f"{A}/sources").json() if s["builtin"])
    assert s["id"] == CHAT and s["motor"] and not s["pools"] and len(s["positions"]) == 84 and s["rights"].startswith("CC BY 4.0")
    assert c.delete(f"{A}/sources/{CHAT}").status_code == 409 and send(c, made(id=CHAT)).status_code == 409 and loaded(c) == []


def test_pools_lie_on_a_finished_map(live, ws):  # noqa: F811
    """Карта посчитана до загрузки источника, а пулы на ней видны: совмещение уже записано."""
    c = live  # noqa: F811
    io.imwrite(ws / "a.png", synthetic.section("L6_M", "myelin", 5)[0])
    project = c.post(A + "/projects", json={"name": "7", "animal": "7", "species": "кошка"}).json()
    s = upload(c, ws / "a.png", stain="myelin", project=project["id"]).json()
    j = finished(c, c.post(f"{A}/sections/{s['id']}/process", json={"pipeline": "myelin", "params": {"candidates": 2}}).json()[0]["id"])
    own = c.get(f"{A}/jobs/{j['id']}/sources").json()
    assert [s["id"] for s in own["sources"]] == [CHAT] and all(set(v) == {CHAT} for v in own["levels"].values())
    send(c, made())
    got, m = c.get(f"{A}/jobs/{j['id']}/sources").json(), c.get(f"{A}/jobs/{j['id']}/map").json()
    assert got["moved"] and m["candidates"][0]["id"] == "L6_M"
    here = got["levels"]["L6_M"]["made-up"]
    assert {(p["side"], p["title"], p["cells"]) for p in here["pools"]} == {("left", "придуманная", 7), ("right", "придуманная", 7)} and here["groups"][0]["color"] == "#112233"
    nine = [Polygon(r["rings"][0]) for r in m["regions"]["L6_M"] if r["name"] == "IX"]
    zone = {s: unary_union([Polygon(r).buffer(0) for m_ in got["levels"]["L6_M"][CHAT]["motor"] if m_["side"] == s for r in m_["rings"]]) for s in ("left", "right")}
    assert all(max(z.intersection(n).area / n.area for n in nine) > 0.8 for z in zone.values())  # самая большая группа IX почти вся внутри области мотонейронов
    for p in here["pools"]:
        q = Polygon(p["rings"][0]).buffer(0)
        assert max(q.intersection(n).area / q.union(n).area for n in nine) > 0.9  # пул лёг туда же, куда та же пластина атласа
    assert here["pools"][0]["chance"] is None and here["pools"][0]["wide"] == []  # файл без разброса читается как прежде
    assert send(c, spread()).status_code == 201
    for p in c.get(f"{A}/jobs/{j['id']}/sources").json()["levels"]["L6_M"]["made-spread"]["pools"]:
        core, wide = (Polygon(p[k][0]).buffer(0) for k in ("rings", "wide"))
        assert p["chance"] == 0.68 and core.area < 0.9 * wide.area and core.difference(wide.buffer(2)).is_empty
    bad = spread()
    bad["positions"]["L6_M"]["pools"][0]["chance"] = 68
    assert send(c, bad).status_code == 422  # доля, а не проценты
    other = next(k for k in got["levels"] if k != "L6_M")
    assert set(got["levels"][other]) == {CHAT}  # про другой уровень загруженный источник молчит

    url = f"{A}/jobs/{j['id']}/sources"
    accepted = c.put(f"{A}/sections/{s['id']}/conclusion", json={"job": j["id"], "level": "L6"})
    assert accepted.is_success, accepted.text
    key = accepted.json()["source_snapshot"]
    assert len(key) == 64
    saved = c.get(url).json()
    assert saved["mode"] == "saved" and saved["levels"]["L6_M"]["made-up"] == here
    changed = made()
    changed["title"] = "Новая версия"
    assert send(c, changed).is_success
    assert c.get(url).json() == saved
    fresh = c.get(url, params={"current": True}).json()
    assert fresh["mode"] == "current"
    assert {v["sha256"] for v in fresh["sources"]} != {v["sha256"] for v in saved["sources"]}
    assert c.delete(A + "/sources/made-up").is_success
    assert c.get(url).json() == saved
    assert "made-up" not in c.get(url + "?current=true").json()["levels"]["L6_M"]
    local = ws / "sources" / "overlays" / f"{key}.json"
    local.write_text("{}", encoding="utf-8")
    assert c.get(url).json()["mode"] == "missing" and not c.get(url).json()["levels"]
    local.unlink()
    assert c.get(url).json()["mode"] == "missing"

    c.put(f"{A}/projects/{s['project']}", json={"name": "7", "species": "крыса"})
    assert c.get(f"{A}/jobs/{j['id']}/sources").json()["sources"] == []  # источник по кошке к крысе не относится
    names = zipfile.ZipFile(stdio.BytesIO(c.get(f"{A}/archive", params={"project": s["project"]}).content)).namelist()
    assert not any("made-up" in n or "sources" in n for n in names)  # чужие права: в архив проекта источник не попадает

