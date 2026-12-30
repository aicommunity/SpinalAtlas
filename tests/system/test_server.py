import json
import time

import cv2
import httpx
import numpy as np
import pytest
from fastapi.testclient import TestClient

from spinalatlas.core.paths import init_workspace
from spinalatlas.server.accounts import AccountError, Accounts, Throttle
from spinalatlas.server.app import create_app
from spinalatlas.service.settings import Settings


def png(tmp_path, name="срез.png", seed=0):
    p = tmp_path / name
    ok, b = cv2.imencode(".png", np.random.default_rng(seed).integers(0, 255, (60, 90, 3), np.uint8))
    p.write_bytes(b.tobytes())
    return p


@pytest.fixture
def ws(tmp_path):
    return init_workspace(tmp_path / "ws")


@pytest.fixture
def local(ws):
    with TestClient(create_app(ws, Settings(orchestrator_port=1))) as c:
        yield c


@pytest.fixture
def net(ws):
    """Сервер, открытый в сеть: вход обязателен."""
    app = create_app(ws, Settings(host="0.0.0.0", orchestrator_port=1))
    a = app.state.accounts
    for name, role in (("наблюдатель", "observer"), ("исследователь", "researcher"), ("админ", "admin")):
        a.create(name, "верный пароль", role, must_change=False)
    with TestClient(app) as c:
        c.app_ = app
        yield c


def enter(c, name, password="верный пароль"):
    r = c.post("/api/v1/auth/login", json={"name": name, "password": password})
    assert r.status_code == 200, r.text
    return r.json()


def upload(c, path, **meta):
    return c.post("/api/v1/sections", files={"file": (path.name, path.read_bytes(), "image/png")}, data={"meta": json.dumps({"name": "Срез 1", **meta})})


def test_network_server_needs_login_and_first_password_change(net, ws):
    assert net.get("/api/v1/health").json()["auth_required"]
    for url in ("/api/v1/sections", "/api/v1/jobs", "/api/v1/atlas", "/api/v1/users", "/api/v1/logs", "/api/v1/status", "/api/v1/checks"):
        assert net.get(url).status_code == 401, url
    note = (ws / "state" / "first-login.txt").read_text(encoding="utf-8")
    password = note.split("Пароль: ")[1].split("\n")[0]
    assert enter(net, "admin", password)["must_change"]
    assert net.get("/api/v1/sections").status_code == 403  # пока пароль не сменён, ничего нельзя
    assert net.post("/api/v1/auth/password", json={"old": password, "new": "коротк"}).status_code == 422
    assert net.post("/api/v1/auth/password", json={"old": password, "new": "новый длинный"}).status_code == 204
    assert net.get("/api/v1/sections").status_code == 200 and not (ws / "state" / "first-login.txt").exists()


def test_every_route_checks_access(net):
    """Новый адрес без проверки прав не пройдёт незамеченным."""
    public = {"/api/v1/health", "/api/v1/auth/me", "/api/v1/auth/login", "/api/v1/auth/logout", "/api/v1/auth/password", "/api/v1/auth/token", "/api/v1/help", "/api/v1/pairing/{i}/answer"}
    assert net.get("/api/v1/openapi.json").status_code == 401
    seen = 0
    for path, methods in net.app_.openapi()["paths"].items():
        for m in methods:
            url = path
            if (m, path) == ("post", "/api/v1/pairing"):  # просит тот, у кого входа ещё нет
                continue
            for k in ("{i}", "{sid}", "{job_id}", "{pid}", "{name}", "{token_id}", "{worker_id}", "{path}"):
                url = url.replace(k, "x")
            if path not in public:
                seen += 1
                assert net.request(m.upper(), url, json={}).status_code in (401, 422), (m, path)
                if net.request(m.upper(), url, json={}).status_code == 422:
                    raise AssertionError(f"{m} {path}: тело проверяется раньше прав")
    assert seen > 35


def test_roles(net, tmp_path):
    f = png(tmp_path)
    enter(net, "наблюдатель")
    assert net.get("/api/v1/sections").status_code == 200 and upload(net, f).status_code == 403
    assert net.put("/api/v1/atlas/L4_M", json={"lines": [], "labels": []}).status_code == 403
    enter(net, "исследователь")
    assert upload(net, f).status_code == 201 and net.get("/api/v1/users").status_code == 403 and net.get("/api/v1/logs").status_code == 403
    enter(net, "админ")
    assert net.get("/api/v1/users").status_code == 200


def test_disabling_or_new_password_ends_session(net):
    enter(net, "наблюдатель")
    net.app_.state.accounts.update("наблюдатель", disabled=True)
    assert net.get("/api/v1/sections").status_code == 401


def test_client_token_lives_until_revoked(net):
    t = net.post("/api/v1/auth/token", json={"name": "исследователь", "password": "верный пароль", "title": "ноутбук"}).json()
    h = {"authorization": f"Bearer {t['token']}"}
    net.cookies.clear()
    assert net.get("/api/v1/sections", headers=h).status_code == 200
    assert net.get("/api/v1/auth/tokens", headers=h).json()[0]["title"] == "ноутбук"
    net.delete(f"/api/v1/auth/tokens/{t['id']}", headers=h)
    assert net.get("/api/v1/sections", headers=h).status_code == 401


def test_login_is_throttled(net):
    codes = [net.post("/api/v1/auth/login", json={"name": "админ", "password": "нет"}).status_code for _ in range(11)]
    assert codes == [401] * 10 + [429]


def test_throttle_forgets_old_failures():
    now = [0.0]
    t = Throttle(2, 10, lambda: now[0])
    t.fail("a"), t.fail("a")
    assert t.blocked("a") and not t.blocked("b")
    now[0] = 11
    assert not t.blocked("a")


def test_foreign_page_cannot_change_anything(local, tmp_path):
    bad = {"origin": "http://evil.example"}
    assert local.post("/api/v1/jobs", json={"items": []}, headers=bad).status_code == 403
    assert local.get("/api/v1/sections", headers={"host": "evil.example"}).status_code == 421  # чужое имя, направленное на 127.0.0.1
    assert local.get("/api/v1/sections").status_code == 200


def test_open_server_without_login_is_refused():
    with pytest.raises(ValueError):
        Settings(host="0.0.0.0", auth=False).check()
    assert Settings(host="0.0.0.0").auth_required and not Settings().auth_required and Settings(host="::1").local


def test_last_admin_stays(tmp_path):
    a = Accounts(tmp_path)
    a.bootstrap()
    for act in (lambda: a.delete("admin"), lambda: a.update("admin", role="observer"), lambda: a.update("admin", disabled=True)):
        with pytest.raises(AccountError):
            act()
    assert a.users()[0]["role"] == "admin" and not a.users()[0]["disabled"]


def test_section_life(local, ws, tmp_path):
    f = png(tmp_path)
    d = upload(local, f, stain="neun", quarter_turns=1).json()
    assert d["id"] == "srez-1" and d["um_per_px"] is None and (d["width"], d["height"]) == (90, 60)
    assert upload(local, f).status_code == 409  # тот же снимок второй раз
    assert upload(local, png(tmp_path, "b.png", 1)).json()["id"] == "srez-1-2"
    r = local.get("/api/v1/sections/srez-1/image", params={"width": 32, "turns": 1})
    assert cv2.imdecode(np.frombuffer(r.content, np.uint8), 1).shape[1] == 32
    (tmp_path / "x.png").write_bytes(b"not an image")
    assert upload(local, tmp_path / "x.png").status_code == 400
    assert local.delete("/api/v1/sections/srez-1").status_code == 204 and local.get("/api/v1/sections/srez-1").status_code == 404
    assert list((ws / "state" / "trash").glob("*/image/original.png"))  # удалённое можно вернуть


def test_two_people_do_not_overwrite_annotation(local, tmp_path):
    upload(local, png(tmp_path))
    url = "/api/v1/sections/srez-1/gray"
    ring = [[1, 1], [50, 1], [50, 50]]
    assert local.get(url).json() is None
    assert local.put(url, json={"xy": ring}).json()["revision"] == 1
    assert local.put(url, json={"xy": ring}).status_code == 409
    assert local.put(url, json={"xy": ring, "base": 1}).json()["revision"] == 2


def test_atlas_edit_unchanged_gives_same_regions(local, ws):
    from spinalatlas.core.paths import RESOURCES
    e = local.get("/api/v1/atlas/L4_M").json()
    body = {k: e[k] for k in ("lines", "virtual", "labels", "revision")}
    assert local.post("/api/v1/atlas/L4_M/check", json=body).json()["problems"] == []
    r = local.put("/api/v1/atlas/L4_M", json={**body, "reviewed": True}).json()
    assert r["reviewed"] and r["revision"] == 1 and r["author"] == "локально"
    key = lambda p: [(f["properties"]["name"], f["geometry"]) for f in json.loads(p.read_text(encoding="utf-8"))["features"]]
    assert key(ws / "atlas_edits/regions/L4_M.geojson") == key(RESOURCES / "atlas/regions/L4_M.geojson")
    assert local.put("/api/v1/atlas/L4_M", json=body).status_code == 409  # устаревшая копия
    row = next(p for p in local.get("/api/v1/atlas").json() if p["id"] == "L4_M")
    assert row["reviewed"] and row["edited"]
    assert not local.delete("/api/v1/atlas/L4_M").json()["edited"] and list((ws / "atlas_edits/history").iterdir())


def test_atlas_problem_blocks_review_and_snap_works(local):
    e = local.get("/api/v1/atlas/L4_M").json()
    body = {"lines": e["lines"][:-3], "virtual": [], "labels": e["labels"], "revision": 0}
    assert local.put("/api/v1/atlas/L4_M", json={**body, "reviewed": True}).status_code == 422
    assert local.put("/api/v1/atlas/L4_M", json=body).json()["problems"]
    line = max(e["lines"], key=len)
    r = local.post("/api/v1/atlas/L4_M/snap", json={"points": line[::4] + [line[-1]]})
    assert len(r.json()["points"]) > 2
    assert local.post("/api/v1/atlas/L4_M/snap", json={"points": [[0, 0], [9999, 0]]}).status_code == 422
    assert local.get("/api/v1/atlas/нет").status_code == 404


def test_queue_outage_is_explained(local):
    r = local.get("/api/v1/jobs")
    assert r.status_code == 503 and "оркестратор" in r.json()["detail"]
    assert local.get("/api/v1/status").json()["queue"] is None  # остальное работает


def test_result_files_stay_inside(local, ws):
    d = ws / "runs" / "abc123"
    d.mkdir()
    (d / "report.html").write_text("<p>ок", encoding="utf-8")
    (ws / "state" / "secrets2.txt").write_text("тайна", encoding="utf-8")
    r = local.get("/api/v1/jobs/abc123/files/report.html")
    assert r.text == "<p>ок" and "sandbox" in r.headers["content-security-policy"]
    for bad in ("..%2f..%2fstate%2fsecrets2.txt", "%2e%2e/%2e%2e/state/secrets2.txt", "C:%2fWindows%2fwin.ini"):
        assert local.get(f"/api/v1/jobs/abc123/files/{bad}").status_code in (400, 404)
    assert local.get("/api/v1/jobs/abc123/archive").content[:2] == b"PK"


def test_password_check_time_does_not_reveal_names(tmp_path):
    a = Accounts(tmp_path)
    a.create("есть", "верный пароль", "observer")

    def t(name):
        best = 9.0
        for _ in range(3):
            s = time.perf_counter()
            a.login(name, "неверный")
            best = min(best, time.perf_counter() - s)
        return best
    assert t("нету") > 0.5 * t("есть")
    assert httpx  # клиент нужен TestClient
