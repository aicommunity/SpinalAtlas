"""Проекты, перенос прежних срезов, доступ из сети."""
import json

import pytest
from fastapi.testclient import TestClient

from spinalatlas.core.paths import init_workspace
from spinalatlas.server.app import create_app
from spinalatlas.service.settings import Settings, load
from tests.system.test_server import png, upload


@pytest.fixture
def ws(tmp_path):
    return init_workspace(tmp_path / "ws")


@pytest.fixture
def c(ws):
    with TestClient(create_app(ws, Settings(orchestrator_port=1))) as c:
        yield c


def test_section_always_has_a_project(c, tmp_path):
    p = c.post("/api/v1/projects", json={"name": "Кошка 12", "animal": "12", "group": "контроль"}).json()
    assert c.post("/api/v1/projects", json={"name": "кошка 12"}).status_code == 409
    a = upload(c, png(tmp_path, "a.png", 1), project=p["id"]).json()
    b = upload(c, png(tmp_path, "b.png", 2), animal="12").json()  # тот же зверь — тот же проект
    d = upload(c, png(tmp_path, "c.png", 3), animal="13").json()
    e = upload(c, png(tmp_path, "d.png", 4)).json()
    assert a["project"] == b["project"] == p["id"] and a["animal"] == "12" and a["project_name"] == "Кошка 12"
    assert (d["project_name"], e["project_name"]) == ("13", "Без животного")
    assert upload(c, png(tmp_path, "e.png", 5), project="нет").status_code == 404
    full = c.get(f"/api/v1/projects/{p['id']}").json()
    assert full["counts"]["sections"] == 2 and full["sections"][0]["work"] is None  # очередь недоступна, а проект открывается
    assert [q["name"] for q in c.get("/api/v1/projects").json()] == ["Без животного", "13", "Кошка 12"]


def test_project_with_sections_is_not_deleted(c, tmp_path):
    p = c.post("/api/v1/projects", json={"name": "А"}).json()["id"]
    q = c.post("/api/v1/projects", json={"name": "Б"}).json()["id"]
    s = upload(c, png(tmp_path), project=p).json()
    assert c.delete(f"/api/v1/projects/{p}").status_code == 409
    meta = {k: s[k] for k in ("name", "stain", "um_per_px", "segment", "quarter_turns", "note")}
    assert c.put(f"/api/v1/sections/{s['id']}", json={**meta, "name": "Новое"}).json()["project"] == p  # проект не назван — не меняется
    assert c.put(f"/api/v1/sections/{s['id']}", json={**meta, "project": q}).json()["project_name"] == "Б"
    assert c.delete(f"/api/v1/projects/{p}").status_code == 204 and c.get(f"/api/v1/projects/{p}").status_code == 404


def test_old_workspace_is_adopted(ws, tmp_path):
    """Рабочее пространство первой сборки: у срезов нет проекта, животное записано у каждого."""
    with TestClient(create_app(ws, Settings(orchestrator_port=1))) as c:
        ids = [upload(c, png(tmp_path, f"{i}.png", i), name=f"с{i}").json()["id"] for i in range(4)]
    before = {}
    for i, animal in zip(ids, ("К1", " к1 ", "", "К2")):
        f = ws / "images" / i / "section.json"
        d = json.loads(f.read_text(encoding="utf-8"))
        d.pop("project")
        before[i] = {**d, "animal": animal}
        f.write_text(json.dumps(before[i], ensure_ascii=False), encoding="utf-8")
    import shutil
    shutil.rmtree(ws / "projects")
    with TestClient(create_app(ws, Settings(orchestrator_port=1))) as c:
        s = {q["id"]: q for q in c.get("/api/v1/sections").json()}
        names = {p["id"]: p["name"] for p in c.get("/api/v1/projects").json()}
    assert [names[s[i]["project"]] for i in ids] == ["К1", "К1", "Без животного", "К2"]
    kept = json.loads(next((ws / "state" / "backup").glob("sections-*.json")).read_text(encoding="utf-8"))
    assert kept == before  # прежние описания можно вернуть
    assert all({k: v for k, v in s[i].items() if k in before[i] and k != "animal"} == {k: v for k, v in before[i].items() if k != "animal"} for i in ids)


def test_network_opens_only_with_a_password(c, ws, monkeypatch):
    s = c.get("/api/v1/access").json()
    assert not s["open"] and not s["changeable"] and s["port"] == 8420
    assert c.put("/api/v1/access", json={"open": True, "name": "а", "password": "длинный пароль"}).status_code == 409  # сервер запущен без надзирателя
    monkeypatch.setenv("SPINALATLAS_SUPERVISED", "1")
    assert c.put("/api/v1/access", json={"open": True}).status_code == 422
    assert c.put("/api/v1/access", json={"open": True, "name": "хозяин", "password": "123"}).status_code == 422
    assert load(ws).local
    assert c.put("/api/v1/access", json={"open": True, "name": "хозяин", "password": "длинный пароль"}).status_code == 202
    new = load(ws)
    assert not new.local and new.auth_required and (ws / "state" / "server.restart").exists()
    with TestClient(create_app(ws, new)) as net:
        assert net.get("/api/v1/projects").status_code == 401
        assert net.post("/api/v1/auth/login", json={"name": "хозяин", "password": "длинный пароль"}).json()["role"] == "admin"
        assert net.get("/api/v1/access").json()["open"]
        assert not (ws / "state" / "first-login.txt").exists()  # второй администратор не нужен
        far = TestClient(net.app, client=("10.0.0.7", 5000))
        far.post("/api/v1/auth/login", json={"name": "хозяин", "password": "длинный пароль"})
        assert far.put("/api/v1/access", json={"open": False}).status_code == 403  # с чужого компьютера нельзя
        assert net.get("/api/v1/access").json()["seen"]["address"] == "10.0.0.7"
        assert net.put("/api/v1/access", json={"open": False}).status_code == 202
    assert load(ws).local


def test_contour_and_points_reach_the_queue(c, tmp_path, monkeypatch):
    """Обведённое и отмеченное человеком уходит в расчёт при любой окраске."""
    sent = []

    async def call(method, path, body=None, params=None):
        sent.append(body)
        return []
    monkeypatch.setattr(c.app.state.queue, "call", call)
    s = upload(c, png(tmp_path), stain="myelin", quarter_turns=1, um_per_px=2).json()["id"]
    url = f"/api/v1/sections/{s}"
    c.post(f"{url}/process", json={"pipeline": "myelin"})
    assert sent[-1]["items"][0]["params"] | {"quarter_turns": 1, "um_per_px": 2, "gray": None} == sent[-1]["items"][0]["params"]
    c.put(f"{url}/gray", json={"xy": [[0, 0], [9, 0], [9, 9]], "quarter_turns": 1})
    c.post(f"{url}/process", json={"pipeline": "myelin"})
    assert sent[-1]["items"][0]["params"]["gray"].startswith(f"annotations/{s}/history/gray-0001-")
    assert c.post(f"{url}/process", json={"pipeline": "neurons-from-points"}).status_code == 422
    area = {"name": "A", "x": 0, "y": 0, "width": 5, "height": 5}
    c.put(f"{url}/points", json={"points": [{"x": 1, "y": 1}], "areas": [area]})
    assert "отдельные участки" in c.post(f"{url}/process", json={"pipeline": "neurons-from-points"}).json()["detail"]
    c.put(f"{url}/points", json={"points": [{"x": 1, "y": 1}], "base": 1})
    c.post(f"{url}/process", json={"pipeline": "neurons-from-points"})
    assert sent[-1]["items"][0]["params"]["points"].startswith(f"annotations/{s}/history/points-0002-") and "cells" not in sent[-1]["items"][0]["params"]


def test_only_reachable_addresses_are_offered(monkeypatch):
    """На машине с Docker десяток внутренних сетей: коллегам их показывать нельзя."""
    from collections import namedtuple

    from spinalatlas.server import network
    A, U = namedtuple("A", "family address"), namedtuple("U", "isup")
    cards = {"lo": "127.0.0.1", "docker0": "172.17.0.1", "br-099a8ca6078e": "172.18.0.1", "vEthernet (WSL)": "172.30.0.1", "tun": "10.8.1.7", "eth0": "10.0.0.12", "eth1": "10.9.9.9"}
    monkeypatch.setattr(network.psutil, "net_if_addrs", lambda: {n: [A(network.socket.AF_INET, a)] for n, a in cards.items()})
    monkeypatch.setattr(network.psutil, "net_if_stats", lambda: {n: U(n != "eth1") for n in cards})
    monkeypatch.setattr(network, "_main_address", lambda: "10.0.0.12")
    assert network.addresses() == ["10.0.0.12", "10.8.1.7"]
    assert network.own("172.17.0.1") and not network.own("10.0.0.99")


def test_deleted_section_and_project_come_back(c, tmp_path):
    p = c.post("/api/v1/projects", json={"name": "Кошка 12"}).json()["id"]
    s = upload(c, png(tmp_path, "a.png", 1), project=p, name="Срез").json()
    c.put(f"/api/v1/sections/{s['id']}/gray", json={"xy": [[1, 1], [50, 1], [50, 40]]})
    c.delete(f"/api/v1/sections/{s['id']}")
    t = c.get("/api/v1/trash").json()
    assert [(q["kind"], q["name"], q["project"]) for q in t] == [("section", "Срез", "Кошка 12")]
    assert c.post(f"/api/v1/trash/{t[0]['id']}/restore").json() == {"kind": "section", "id": s["id"]}
    d = c.get(f"/api/v1/sections/{s['id']}").json()
    assert d["has_gray"] and d["project"] == p and c.get("/api/v1/trash").json() == []
    c.delete(f"/api/v1/sections/{s['id']}")
    c.delete(f"/api/v1/projects/{p}")
    again = upload(c, png(tmp_path, "b.png", 2), name="Срез").json()["id"]  # прежний номер занят другим снимком
    rows = {q["kind"]: q["id"] for q in c.get("/api/v1/trash").json()}
    back = c.post(f"/api/v1/trash/{rows['section']}/restore").json()["id"]
    assert back != again and c.get(f"/api/v1/sections/{back}").json()["project_name"] == "Без животного"  # проект ещё в корзине
    assert c.post(f"/api/v1/trash/{rows['project']}/restore").json() == {"kind": "project", "id": p}
    assert c.post("/api/v1/trash/../restore").status_code in (404, 405) and c.post("/api/v1/trash/1-нет/restore").status_code == 404


def test_same_picture_is_not_restored_twice(c, tmp_path):
    s = upload(c, png(tmp_path, "a.png", 1)).json()["id"]
    c.delete(f"/api/v1/sections/{s}")
    upload(c, png(tmp_path, "a.png", 1), name="Снова")
    assert "Снова" in c.post(f"/api/v1/trash/{c.get('/api/v1/trash').json()[0]['id']}/restore").json()["detail"]


def test_species_reaches_the_section(c, tmp_path):
    p = c.post("/api/v1/projects", json={"name": "Крыса 1", "species": "крыса"}).json()
    about = c.get("/api/v1/atlas/about").json()
    assert p["species"] == "крыса" and about["species"] == "кошка" and len(about["segments"]) == 33
    s = upload(c, png(tmp_path, "r.png", 5), project=p["id"]).json()
    assert c.get(f"/api/v1/sections/{s['id']}").json()["species"] == "крыса"
    assert c.post("/api/v1/projects", json={"name": "Без вида"}).json()["species"] == ""
