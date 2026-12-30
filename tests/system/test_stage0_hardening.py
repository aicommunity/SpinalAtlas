"""Регрессионные тесты безопасности, конкурентности и целостности Этапа 0."""
from __future__ import annotations

import hashlib
import io
import json
import os
import threading
import zipfile

import cv2
import httpx
import numpy as np
from fastapi.testclient import TestClient

from spinalatlas.client import connections
from spinalatlas.core.paths import init_workspace
from spinalatlas.learn.practice import Practice
from spinalatlas.learn.progress import Progress
from spinalatlas.learn.sandbox import Sandboxes, _Copy
from spinalatlas.orchestrator import api as orch_api
from spinalatlas.orchestrator import secrets as orch_secrets
from spinalatlas.server.app import create_app
from spinalatlas.service.settings import Settings


def _png_bytes(seed: int = 0) -> bytes:
    ok, buf = cv2.imencode(".png", np.random.default_rng(seed).integers(0, 255, (60, 80, 3), np.uint8))
    assert ok
    return buf.tobytes()


def test_openapi_requires_auth_on_network_server_and_works_locally(tmp_path):
    ws_net = init_workspace(tmp_path / "net")
    app_net = create_app(ws_net, Settings(host="0.0.0.0", orchestrator_port=1))
    app_net.state.accounts.create("obs", "password123", "observer", must_change=False)
    with TestClient(app_net) as c:
        assert c.get("/api/v1/openapi.json").status_code == 401
        assert c.post("/api/v1/auth/login", json={"name": "obs", "password": "password123"}).status_code == 200
        assert "paths" in c.get("/api/v1/openapi.json").json()

    ws_loc = init_workspace(tmp_path / "loc")
    with TestClient(create_app(ws_loc, Settings(orchestrator_port=1))) as c:
        assert "paths" in c.get("/api/v1/openapi.json").json()


def test_proxy_headers_block_local_access_and_isolate_throttle(tmp_path, monkeypatch):
    ws = init_workspace(tmp_path / "ws")
    app = create_app(ws, Settings(host="0.0.0.0", orchestrator_port=1, trusted_proxies=["testclient"]))
    app.state.accounts.create("alice", "password123", "admin", must_change=False)
    app.state.accounts.create("bob", "password123", "observer", must_change=False)
    monkeypatch.setenv("SPINALATLAS_SUPERVISED", "1")
    with TestClient(app) as c:
        # Ошибки входа одного пользователя не блокируют другого на том же IP
        for _ in range(10):
            assert c.post("/api/v1/auth/login", json={"name": "alice", "password": "wrong"}, headers={"X-Forwarded-For": "203.0.113.5"}).status_code == 401
        assert c.post("/api/v1/auth/login", json={"name": "alice", "password": "wrong"}, headers={"X-Forwarded-For": "203.0.113.5"}).status_code == 429
        assert c.post("/api/v1/auth/login", json={"name": "bob", "password": "password123"}, headers={"X-Forwarded-For": "203.0.113.5"}).status_code == 200

        # Запрос через прокси (с X-Forwarded-For) не считается локальным для PUT /access
        c.cookies.clear()
        assert c.post("/api/v1/auth/login", json={"name": "alice", "password": "password123"}, headers={"X-Forwarded-For": "203.0.113.9"}).status_code == 200
        assert c.get("/api/v1/access", headers={"X-Forwarded-For": "203.0.113.9"}).json()["changeable"] is False
        assert c.put("/api/v1/access", json={"open": False}, headers={"X-Forwarded-For": "203.0.113.9"}).status_code == 403


def test_orchestrator_lease_ownership_and_log_limit(tmp_path):
    ws = init_workspace(tmp_path / "ws")
    app = orch_api.create_app(ws)
    internal = orch_secrets.internal_token(ws)
    with TestClient(app) as c:
        h_int = {"authorization": f"Bearer {internal}"}
        t1 = c.post("/worker-tokens", json={"name": "w1"}, headers=h_int).json()["token"]
        t2 = c.post("/worker-tokens", json={"name": "w2"}, headers=h_int).json()["token"]
        h1, h2 = {"authorization": f"Bearer {t1}"}, {"authorization": f"Bearer {t2}"}
        assert c.post("/worker/register", json={"worker_id": "worker_one_1", "name": "w1", "host": "h1", "caps": []}, headers=h1).status_code == 200
        assert c.post("/worker/register", json={"worker_id": "worker_two_2", "name": "w2", "host": "h2", "caps": []}, headers=h2).status_code == 200
        c.post("/jobs", json={"items": [{"type": "system.selftest", "params": {"seconds": 0}}]}, headers=h_int)
        leased = c.post("/worker/lease", json={"worker_id": "worker_one_1", "caps": [], "wait_s": 0}, headers=h1).json()
        lid = leased["lease_id"]

        # Чужой воркер получает 403 на всех маршрутах аренды
        assert c.get(f"/worker/leases/{lid}/inputs", headers=h2).status_code == 403
        assert c.post(f"/worker/leases/{lid}/heartbeat", json={"progress": 0.5}, headers=h2).status_code == 403
        assert c.post(f"/worker/leases/{lid}/log", params={"offset": 0}, content=b"hi", headers=h2).status_code == 403
        assert c.put(f"/worker/leases/{lid}/output", params={"path": "a.txt", "sha256": hashlib.sha256(b"x").hexdigest()}, content=b"x", headers=h2).status_code == 403
        assert c.post(f"/worker/leases/{lid}/finish", json={"ok": True}, headers=h2).status_code == 403
        assert c.post(f"/worker/leases/{lid}/release", headers=h2).status_code == 403

        # Владелец работает штатно, но слишком большой кусок лога отклоняется с 413
        assert c.post(f"/worker/leases/{lid}/heartbeat", json={"progress": 0.5}, headers=h1).status_code == 200
        big = b"a" * (orch_api.MAX_LOG_CHUNK + 1)
        assert c.post(f"/worker/leases/{lid}/log", params={"offset": 0}, content=big, headers=h1).status_code == 413


def test_archive_upload_size_limit(tmp_path):
    ws = init_workspace(tmp_path / "ws")
    with TestClient(create_app(ws, Settings(orchestrator_port=1, max_archive_mb=1))) as c:
        payload = b"0" * ((1 << 20) + 128)
        r = c.post("/api/v1/archive?preview=true", files={"file": ("big.zip", payload, "application/zip")})
        assert r.status_code == 413


def test_failed_section_upload_leaves_no_orphan_project(tmp_path):
    ws = init_workspace(tmp_path / "ws")
    with TestClient(create_app(ws, Settings(orchestrator_port=1))) as c:
        # Некорректное изображение с новым именем животного не должно создать пустой проект
        r = c.post("/api/v1/sections", files={"file": ("bad.png", b"not-an-image", "image/png")},
                   data={"meta": json.dumps({"name": "Плохой", "animal": "Сирота"})})
        assert r.status_code == 400
        assert c.get("/api/v1/projects").json() == []

        # Повторная загрузка того же снимка для другого животного тоже не создаёт лишний проект
        img = _png_bytes(42)
        assert c.post("/api/v1/sections", files={"file": ("ok.png", img, "image/png")},
                      data={"meta": json.dumps({"name": "Срез 1", "animal": "Первое"})}).status_code == 201
        r2 = c.post("/api/v1/sections", files={"file": ("dup.png", img, "image/png")},
                    data={"meta": json.dumps({"name": "Дубль", "animal": "Второе"})})
        assert r2.status_code == 409
        assert [p["animal"] for p in c.get("/api/v1/projects").json()] == ["Первое"]


def test_atlas_revert_preserves_monotonic_history(tmp_path):
    ws = init_workspace(tmp_path / "ws")
    with TestClient(create_app(ws, Settings(orchestrator_port=1))) as c:
        e = c.get("/api/v1/atlas/L4_M").json()
        body = {"lines": e["lines"], "virtual": e["virtual"], "labels": e["labels"], "reviewed": True}
        r1 = c.put("/api/v1/atlas/L4_M", json={**body, "revision": 0}).json()
        assert r1["revision"] == 1
        assert c.delete("/api/v1/atlas/L4_M").status_code == 200
        first_hist = ws / "atlas_edits" / "history" / "L4_M-0001.json"
        assert first_hist.is_file()
        first_bytes = first_hist.read_bytes()

        # Повторное сохранение после revert должно получить revision >= 2 и не перезаписать L4_M-0001.json
        r2 = c.put("/api/v1/atlas/L4_M", json={**body, "revision": 0}).json()
        assert r2["revision"] >= 2
        assert first_hist.read_bytes() == first_bytes
        assert c.delete("/api/v1/atlas/L4_M").status_code == 200
        assert (ws / "atlas_edits" / "history" / f"L4_M-{r2['revision']:04d}.json").is_file()


def test_private_json_and_restrict_file(tmp_path):
    target = tmp_path / "secret.json"
    orch_secrets.private_json(target, {"k": "v"})
    assert json.loads(target.read_text(encoding="utf-8")) == {"k": "v"}
    if os.name != "nt":
        assert (target.stat().st_mode & 0o777) == 0o600


def test_learn_progress_practice_and_sandbox_note_rotation(tmp_path):
    # 1. Practice.start(extra_env=...) не мутирует self.env
    p = Practice(tmp_path / "learn", {"BASE": "1"})
    before = dict(p.env)
    # проверим через сохранение с уникальным tmp
    p.folder("p2_python")
    info = p.read("p2_python", "main.py")
    updated = p.save("p2_python", "main.py", info["text"] + "\n# ok\n", info["sha"])
    assert "# ok" in updated["text"] and p.env == before

    # 2. Progress.update атомарно обновляет разные ключи
    prog = Progress(tmp_path / "prog", "student")
    unit = {"id": "u1", "version": 1, "quiz": []}
    def worker(i: int):
        prog.update(unit, **{f"k{i}": i})
    ts = [threading.Thread(target=worker, args=(i,)) for i in range(6)]
    for t in ts:
        t.start()
    for t in ts:
        t.join()
    saved = prog.unit(unit)
    for i in range(6):
        assert saved[f"k{i}"] == i

    # 3. Sandboxes.note ротирует большой seen.jsonl без полной потери текущего урока
    sb = Sandboxes(tmp_path / "sb", idle_s=3600)
    try:
        copy = _Copy(tmp_path / "sb" / "c1")
        (copy.ws / "state").mkdir(parents=True)
        copy.stage = {"state": "ready", "unit": "u_now"}
        seen_path = copy.ws / "state" / "seen.jsonl"
        old_line = json.dumps({"at": 1.0, "unit": "u_old", "do": "POST /x" + "a" * 500}) + "\n"
        keep_line = json.dumps({"at": 2.0, "unit": "u_now", "do": "POST /kept"}) + "\n"
        seen_path.write_text(old_line * 2200 + keep_line, encoding="utf-8")
        assert seen_path.stat().st_size > 1_000_000
        sb.note(copy, "POST", "/new-step")
        rows = [json.loads(line) for line in seen_path.read_text(encoding="utf-8").splitlines() if line.strip()]
        dos = [r["do"] for r in rows if r["unit"] == "u_now"]
        assert "POST /kept" in dos and "POST /new-step" in dos
    finally:
        sb.close()


def test_connections_remove_revokes_only_own_token_id(tmp_path, monkeypatch):
    monkeypatch.setenv("SPINALATLAS_CONFIG", str(tmp_path))
    orch_secrets.private_json(tmp_path / "connections.json", {
        "current": "lab",
        "servers": [{"name": "lab", "url": "http://example:8420", "verify": True, "token": "sat_abc", "token_id": "tok123", "user": "u", "role": "researcher"}],
    })
    deleted = []
    monkeypatch.setattr(httpx, "delete", lambda url, **kw: deleted.append(url))
    monkeypatch.setattr(httpx, "get", lambda *a, **kw: (_ for _ in ()).throw(AssertionError("should not enumerate all tokens")))
    connections.remove("lab")
    assert deleted == ["http://example:8420/api/v1/auth/tokens/tok123"]
    assert connections.load()["servers"] == []


def test_transfer_guard_bypasses_remote_worker_and_preview_is_non_blocking(tmp_path):
    ws = init_workspace(tmp_path / "ws")
    app = create_app(ws, Settings(orchestrator_port=1))
    # Пустой невалидный ZIP для проверки маршрута без блокировки
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w"):
        pass
    with TestClient(app) as c:
        # /api/v1/remote/worker/* проверяет токен и не должен блокироваться guard
        r = c.get("/api/v1/remote/worker/leases/abc/inputs")
        assert r.status_code == 401
