"""Поиск серверов в сети и подключение с подтверждением на сервере."""
import json
import socket
import threading

import httpx
import pytest
import uvicorn

from spinalatlas.client import connections
from spinalatlas.core.paths import init_workspace
from spinalatlas.server.app import create_app
from spinalatlas.server.routes.pairing import LIVE_S, Pairing
from spinalatlas.service import discovery
from spinalatlas.service.settings import Settings
from tests.system.test_server import enter, net, ws  # noqa: F401
from tests.system.test_worker import free_port, wait

A = "/api/v1"
ABOUT = {"service": "spinalatlas", "id": "w1", "name": "Сервер", "port": 8420, "scheme": "http", "version": "0.0.1", "build": "x"}
HERE = [("127.0.0.1", "127.0.0.1")]


def test_open_server_is_found_and_strangers_are_ignored():
    b = discovery.Beacon(lambda: ABOUT, port=0, host="127.0.0.1")
    try:
        assert discovery.find(0.6, b.port, HERE) == [{"url": "http://127.0.0.1:8420", "name": "Сервер", "version": "0.0.1", "build": "x", "id": "w1"}]
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.settimeout(0.4)
            for word in (b"hello", b"spinalatlas? ab", b"\xff" * 200):  # на чужие слова сервер молчит
                s.sendto(word, ("127.0.0.1", b.port))
            with pytest.raises(OSError):
                s.recvfrom(100)
    finally:
        b.close()
    assert discovery.find(0.3, b.port, HERE) == []


def test_forged_answers_are_dropped():
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        s.bind(("127.0.0.1", 0))
        s.settimeout(3)

        def lie():
            _, who = s.recvfrom(256)
            for d in ({**ABOUT, "nonce": "0" * 16}, {"service": "другое"}, [], {**ABOUT, "nonce": None}):
                s.sendto(json.dumps(d).encode(), who)
            s.sendto(b"\x00{", who)
        t = threading.Thread(target=lie)
        t.start()
        assert discovery.find(0.5, s.getsockname()[1], HERE) == []
        t.join()


def test_only_open_server_answers(ws, monkeypatch):  # noqa: F811
    from fastapi.testclient import TestClient
    made = []
    monkeypatch.setattr(discovery, "Beacon", lambda about: made.append(about()) or type("B", (), {"close": lambda self: None})())
    for s, n in ((Settings(orchestrator_port=1), 0), (Settings(host="0.0.0.0", orchestrator_port=1, discoverable=False), 0), (Settings(host="0.0.0.0", port=8500, orchestrator_port=1), 1)):
        with TestClient(create_app(ws, s)):
            assert len(made) == n
    assert made[0]["port"] == 8500 and set(made[0]) == set(ABOUT)  # ничего лишнего о себе сервер не говорит


def test_administrator_decides(net):  # noqa: F811
    c = net
    secret = "s" * 40
    r = c.post(f"{A}/pairing", json={"title": "ПК-7", "secret": secret})
    assert r.status_code == 201 and len(r.json()["code"]) == 6
    i, mine = r.json()["id"], {"title": "ПК-7", "secret": secret}
    assert c.post(f"{A}/pairing/{i}/answer", json=mine).json() == {"state": "waiting"}
    assert c.get(f"{A}/pairing").status_code == 401 and c.post(f"{A}/pairing/{i}/decision", json={"allow": True, "user": "админ"}).status_code == 401
    enter(c, "исследователь")
    assert c.get(f"{A}/pairing").status_code == 403 and c.post(f"{A}/pairing/{i}/decision", json={"allow": True, "user": "админ"}).status_code == 403
    enter(c, "админ")
    q = c.get(f"{A}/pairing").json()
    assert q[0]["code"] == r.json()["code"] and "secret" not in q[0]
    assert c.post(f"{A}/pairing/{i}/decision", json={"allow": True, "user": "никто"}).status_code == 422
    assert c.post(f"{A}/pairing/{i}/decision", json={"allow": True, "name": "ПК-7", "role": "admin"}).status_code == 422  # права администратора так не выдают
    assert c.post(f"{A}/pairing/{i}/decision", json={"allow": True, "name": "pk7", "role": "observer"}).status_code == 204
    assert c.post(f"{A}/pairing/{i}/decision", json={"allow": False}).status_code == 404  # решено
    assert c.post(f"{A}/pairing/{i}/answer", json={**mine, "secret": "x" * 40}).status_code == 404
    got = c.post(f"{A}/pairing/{i}/answer", json=mine).json()
    assert got["state"] == "allowed" and got["user"] == "pk7" and got["role"] == "observer"
    assert c.post(f"{A}/pairing/{i}/answer", json=mine).status_code == 404  # токен отдаётся один раз
    c.post(f"{A}/auth/logout")
    h = {"authorization": f"Bearer {got['token']}"}
    assert c.get(f"{A}/sections", headers=h).status_code == 200 and c.post(f"{A}/projects", json={"name": "п"}, headers=h).status_code == 403


def test_requests_expire_and_are_limited():
    now = [0.0]
    p = Pairing(lambda: now[0])
    p.ask("a", "s" * 40, "1")
    p.ask("b", "s" * 40, "1")
    with pytest.raises(Exception, match="много"):
        p.ask("c", "s" * 40, "1")
    now[0] = LIVE_S + 1
    assert p.waiting() == [] and p.ask("c", "s" * 40, "1")["code"]


def test_client_connects_after_permission(tmp_path, monkeypatch):
    """Настоящий сервер: клиент просит, администратор разрешает, подключение сохраняется без пароля."""
    monkeypatch.setenv("SPINALATLAS_CONFIG", str(tmp_path / "config"))
    port = free_port()
    app = create_app(init_workspace(tmp_path / "ws"), Settings(port=port, orchestrator_port=1, auth=True))
    app.state.accounts.create("admin1", "верный пароль", "admin", must_change=False)
    s = uvicorn.Server(uvicorn.Config(app, port=port, log_config=None))
    t = threading.Thread(target=s.run, daemon=True)
    t.start()
    wait(lambda: s.started, 20)
    try:
        url = f"http://127.0.0.1:{port}"
        d = connections.ask(url, "лаборатория")
        assert d["state"] == "waiting" and connections.answer(d["id"], d["_"]) == {"state": "waiting"}
        with httpx.Client(base_url=url + A) as c:
            c.post("/auth/login", json={"name": "admin1", "password": "верный пароль"})
            assert c.get("/pairing").json()[0]["code"] == d["code"]
            c.post(f"/pairing/{d['id']}/decision", json={"allow": True, "user": "admin1"})
        r = connections.answer(d["id"], d["_"])
        assert r["state"] == "allowed" and "token" not in r["connection"] and connections.current()["name"] == "лаборатория"
        assert httpx.get(f"{url}{A}/sections", headers={"authorization": f"Bearer {connections.current()['token']}"}).status_code == 200
    finally:
        s.should_exit = True
        t.join(20)
