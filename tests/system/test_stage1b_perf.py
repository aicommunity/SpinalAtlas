"""Stage 1B tests: metadata index, SQLite indexes, single-flight LRU thumbs, DELETE annotations, staged ZIP import."""
from __future__ import annotations

import io as pyio
import json
import sqlite3
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import cv2
import numpy as np
from fastapi.testclient import TestClient

from spinalatlas.core import io as core_io
from spinalatlas.core.paths import init_workspace
from spinalatlas.orchestrator.store import Queue
from spinalatlas.server.app import create_app
from spinalatlas.server.sections import Meta, Sections, write_json
from spinalatlas.service.settings import Settings

A = "/api/v1"


def _app(path):
    app = create_app(init_workspace(path), Settings(orchestrator_port=1))

    async def fake_queue(method, route, body=None, params=None):
        if route == "/sections":
            return {}
        if route == "/jobs/adopt":
            return [j["id"] for j in (body or {}).get("jobs", [])]
        return []

    app.state.queue.call = fake_queue
    return app


def _png_bytes(w: int = 120, h: int = 90, seed: int = 0) -> bytes:
    img = np.full((h, w, 3), 230, np.uint8)
    cv2.circle(img, (w // 2 + (seed % 7), h // 2), 20, (70, 90, 110), -1)
    ok, buf = cv2.imencode(".png", img)
    assert ok
    return buf.tobytes()


def test_project_get_200_sections_fast_and_project_scoped(tmp_path):
    """200 срезов в проекте + крупный points.json в другом проекте: GET /projects/{pid} быстрый и не читает чужой points.json."""
    ws = tmp_path / "ws"
    with TestClient(_app(ws)) as c:
        p1 = c.post(f"{A}/projects", json={"name": "Большой проект"}).json()["id"]
        p2 = c.post(f"{A}/projects", json={"name": "Чужой проект"}).json()["id"]
        # Быстрая вставка 200 срезов напрямую в структуру рабочего пространства
        img_bytes = _png_bytes(64, 48, 1)
        for i in range(200):
            sid = f"s-{i:03d}"
            folder = ws / "images" / sid
            folder.mkdir(parents=True)
            (folder / "original.png").write_bytes(img_bytes)
            write_json(folder / "section.json", {
                "name": f"Срез {i}", "project": p1, "animal": "", "stain": "myelin",
                "um_per_px": 2.0, "segment": "", "quarter_turns": 0, "note": "",
                "uid": f"{i + 1:032x}", "file": "original.png", "original_name": f"s{i}.png",
                "width": 64, "height": 48, "sha256": f"{i:064x}", "created_by": "test", "created_at": 1000.0 + i,
            })
        # Срез в другом проекте с заведомо битым points.json: by_project(p1) не должен его читать
        other_folder = ws / "images" / "other-sec"
        other_folder.mkdir(parents=True)
        (other_folder / "original.png").write_bytes(img_bytes)
        write_json(other_folder / "section.json", {
            "name": "Чужой", "project": p2, "animal": "", "stain": "neun",
            "um_per_px": 2.0, "segment": "", "quarter_turns": 0, "note": "",
            "uid": f"{999:032x}", "file": "original.png", "original_name": "o.png",
            "width": 64, "height": 48, "sha256": f"{999:064x}", "created_by": "test", "created_at": 2000.0,
        })
        (ws / "annotations" / "other-sec").mkdir(parents=True)
        (ws / "annotations" / "other-sec" / "points.json").write_text("{corrupt", encoding="utf-8")

        # Прогрев кэша + замер
        r0 = c.get(f"{A}/projects/{p1}")
        assert r0.status_code == 200 and len(r0.json()["sections"]) == 200
        t0 = time.perf_counter()
        r1 = c.get(f"{A}/projects/{p1}")
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        assert r1.status_code == 200 and len(r1.json()["sections"]) == 200
        assert elapsed_ms < 250.0, f"GET /projects/{{pid}} took {elapsed_ms:.1f} ms"


def test_sqlite_indexes_and_finish_delete(tmp_path):
    """Индексы SQLite создаются при старте; by_section, finish (с заменой runs/) и delete работают корректно."""
    q = Queue(tmp_path)
    try:
        con = sqlite3.connect(tmp_path / "state" / "queue.sqlite")
        indexes = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='index'")}
        con.close()
        assert {"jobs_state", "jobs_section", "jobs_type", "jobs_lease"} <= indexes

        q.register_worker("w1", "local", "localhost", [], {}, False)
        jobs = q.submit([{"type": "section.myelin", "params": {"image": "images/a.png"}, "section": "sec-1"}], "u")
        jid = jobs[0]["id"]
        leased = q.lease("w1", [])
        assert leased and leased["job"]["id"] == jid
        (tmp_path / "runs" / ".work" / leased["lease_id"] / "out.txt").write_text("v1", encoding="utf-8")
        # Имитируем существующую папку runs/<id>, чтобы проверить безопасную замену и очистку old_dir вне транзакции
        (tmp_path / "runs" / jid).mkdir(parents=True)
        (tmp_path / "runs" / jid / "stale.txt").write_text("old", encoding="utf-8")
        done = q.finish(leased["lease_id"], True, {"ok": True})
        assert done["state"] == "done"
        assert (tmp_path / "runs" / jid / "out.txt").read_text(encoding="utf-8") == "v1"
        assert not (tmp_path / "runs" / jid / "stale.txt").exists()
        assert not list((tmp_path / "runs" / ".work").glob("old-*"))

        # Зависимая задача блокирует удаление родителя
        child = q.submit([{"type": "section.myelin", "params": {"image": "images/a.png"}, "depends_on": [jid]}], "u")[0]
        try:
            q.delete(jid)
            raise AssertionError("delete should fail when dependent exists")
        except Exception as exc:
            assert getattr(exc, "status", None) == 409
        q.cancel(child["id"])
        q.delete(child["id"])
        q.delete(jid)
    finally:
        q.close()


def test_thumbs_single_flight_and_lru_eviction(tmp_path, monkeypatch):
    """Одновременные запросы одной миниатюры декодируют исходник ровно 1 раз; LRU удаляет старые файлы при превышении квоты."""
    ws = tmp_path / "ws"
    (ws / "images").mkdir(parents=True)
    secs = Sections(ws)
    p = tmp_path / "a.png"
    p.write_bytes(_png_bytes(400, 300, 3))
    s = secs.add(p, "a.png", Meta(name="Срез А", project="p1"), "u", move=False)

    calls = 0
    call_lock = threading.Lock()
    orig_imread = core_io.imread

    def slow_imread(path):
        nonlocal calls
        with call_lock:
            calls += 1
        time.sleep(0.05)
        return orig_imread(path)

    monkeypatch.setattr(core_io, "imread", slow_imread)
    with ThreadPoolExecutor(max_workers=8) as pool:
        paths = list(pool.map(lambda _: secs.view(s["id"], 200, 0), range(8)))
    assert len(set(paths)) == 1 and paths[0].is_file()
    assert calls == 1

    # LRU eviction: задаём маленький лимит и создаём 4 разных миниатюры
    monkeypatch.setattr(core_io, "imread", orig_imread)
    secs.max_thumbs_bytes = 12_000
    t1 = secs.view(s["id"], 160, 0)
    time.sleep(0.02)
    t2 = secs.view(s["id"], 180, 0)
    time.sleep(0.02)
    t3 = secs.view(s["id"], 220, 0)
    time.sleep(0.02)
    t4 = secs.view(s["id"], 260, 0)
    total = sum(f.stat().st_size for f in (ws / "state" / "thumbs").rglob("*.jpg"))
    assert t4.is_file()
    assert total <= secs.max_thumbs_bytes or len(list((ws / "state" / "thumbs").rglob("*.jpg"))) < 4
    assert not t1.exists() or not t2.exists() or t3.exists()  # старые вытесняются раньше нового t4


def test_delete_annotation_reverts_and_keeps_history(tmp_path):
    """DELETE /sections/{sid}/{kind} удаляет активную разметку, сохранив её в history/."""
    with TestClient(_app(tmp_path / "ws")) as c:
        p = c.post(f"{A}/projects", json={"name": "П1"}).json()["id"]
        s = c.post(f"{A}/sections", files={"file": ("a.png", pyio.BytesIO(_png_bytes()), "image/png")},
                   data={"meta": json.dumps({"name": "С1", "project": p, "stain": "myelin"})}).json()
        sid = s["id"]
        r = c.put(f"{A}/sections/{sid}/gray", json={"xy": [[10, 10], [40, 10], [40, 40], [10, 40]], "quarter_turns": 0})
        assert r.status_code == 200
        assert c.get(f"{A}/sections/{sid}").json()["has_gray"] is True

        d = c.delete(f"{A}/sections/{sid}/gray")
        assert d.status_code == 204
        assert c.get(f"{A}/sections/{sid}").json()["has_gray"] is False
        assert c.get(f"{A}/sections/{sid}/gray").json() is None
        hist = c.get(f"{A}/sections/{sid}/versions/gray").json()
        assert len(hist) == 1 and hist[0]["revision"] == 1 and hist[0]["active"] is False

        # Недопустимый тип разметки -> 422
        assert c.delete(f"{A}/sections/{sid}/conclusion").status_code == 422


def test_staged_zip_import_uploads_once(tmp_path):
    """preview возвращает staging_id; последующий импорт идёт по staging_id без повторной отправки ZIP."""
    with TestClient(_app(tmp_path / "src")) as src:
        p = src.post(f"{A}/projects", json={"name": "Экспорт"}).json()["id"]
        src.post(f"{A}/sections", files={"file": ("a.png", pyio.BytesIO(_png_bytes(100, 80, 5)), "image/png")},
                 data={"meta": json.dumps({"name": "Срез 1", "project": p, "stain": "myelin"})})
        zbytes = src.get(f"{A}/archive", params={"project": p}).content

    with TestClient(_app(tmp_path / "dst")) as dst:
        prev = dst.post(f"{A}/archive?preview=true", files={"file": ("exp.zip", zbytes, "application/zip")})
        assert prev.status_code == 201
        pdata = prev.json()
        sid = pdata.get("staging_id")
        assert isinstance(sid, str) and len(sid) == 32
        assert len(pdata["sections"]) == 1 and pdata["sections"][0]["state"] == "new"

        # Финальный импорт ТОЛЬКО по staging_id (без file)
        commit = dst.post(f"{A}/archive", data={"staging_id": sid, "resolutions": "{}"})
        assert commit.status_code == 201
        assert len(commit.json()["sections"]) == 1
        assert len(dst.get(f"{A}/sections").json()) == 1

        # Повторное использование уже применённого staging_id возвращает 404
        again = dst.post(f"{A}/archive", data={"staging_id": sid})
        assert again.status_code == 404
