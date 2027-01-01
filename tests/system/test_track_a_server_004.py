"""Регрессионные серверные тесты Трека A (0.0.4): copy project_uid, age non-stale, cascade trash, chunked 409/restart."""
from __future__ import annotations

import json
import time

from fastapi.testclient import TestClient

from spinalatlas.core import io, synthetic
from spinalatlas.server.app import create_app
from spinalatlas.service.settings import Settings
from tests.system.test_frozen import A, finished, live, ws  # noqa: F401
from tests.system.test_server import png, upload

# ruff: noqa: F811


def test_archive_copy_remaps_project_uid_and_preserves_history(live, tmp_path):
    """Импорт архива в режиме mode='copy' переназначает specimen.project_uid (расчёты свежие) и переносит историю правок."""
    c = live
    p = c.post(f"{A}/projects", json={"name": "Копия-тест", "species": "Кошка", "age_group": "adult"}).json()
    img_path = tmp_path / "l4.png"
    io.imwrite(img_path, synthetic.section("L4_M", "myelin", seed=3)[0])
    s = upload(c, img_path, stain="myelin", project=p["id"]).json()
    # Две правки контура, чтобы появилась history/
    c.put(f"{A}/sections/{s['id']}/gray", json={"xy": [[10, 10], [80, 10], [80, 80], [10, 80]], "base": 0})
    c.put(f"{A}/sections/{s['id']}/gray", json={"xy": [[12, 12], [82, 12], [82, 82], [12, 82]], "base": 1})
    job = finished(c, c.post(f"{A}/sections/{s['id']}/process", json={"pipeline": "myelin", "params": {"candidates": 1}}).json()[0]["id"])
    assert c.get(f"{A}/jobs/{job['id']}/inputs").json()["stale"] == []

    zbytes = c.get(f"{A}/archive", params={"project": p["id"], "runs": "last"}).content
    r = c.post(f"{A}/archive", files={"file": ("proj.zip", zbytes, "application/zip")}, data={"mode": "copy", "copy_name": "Копия-тест 2"})
    assert r.status_code == 201, r.text
    rep = r.json()
    new_pid = rep["projects"][0]["id"]
    new_sid = rep["sections"][0]["id"]
    proj = c.get(f"{A}/projects/{new_pid}").json()
    assert proj["counts"]["stale"] == 0, f"Скопированный расчёт не должен быть stale: {proj}"
    assert proj["counts"]["computed"] == 1
    # История версий разметки сохранена
    vers = c.get(f"{A}/sections/{new_sid}/versions/gray").json()
    assert len(vers) >= 2


def test_human_age_text_does_not_invalidate_maps(live, tmp_path):
    """Редактирование текстового поля age ('для людей') не делает готовые расчёты устаревшими."""
    c = live
    p = c.post(f"{A}/projects", json={"name": "Возраст-текст", "species": "Кошка", "age_group": "adult", "age": "взрослая"}).json()
    img_path = tmp_path / "l4.png"
    io.imwrite(img_path, synthetic.section("L4_M", "myelin", seed=3)[0])
    s = upload(c, img_path, stain="myelin", project=p["id"]).json()
    job = finished(c, c.post(f"{A}/sections/{s['id']}/process", json={"pipeline": "myelin", "params": {"candidates": 1}}).json()[0]["id"])
    assert c.get(f"{A}/jobs/{job['id']}/inputs").json()["stale"] == []

    r = c.put(f"{A}/projects/{p['id']}", json={"name": "Возраст-текст", "species": "Кошка", "age_group": "adult", "age": "2 года, самка"})
    assert r.status_code == 200
    assert c.get(f"{A}/jobs/{job['id']}/inputs").json()["stale"] == []


def test_trashed_conclusion_detects_cascade_deleted_project(live, ws, tmp_path):
    """trashed_conclusion видит принятые заключения внутри каскадно удалённого проекта."""
    c = live
    p = c.post(f"{A}/projects", json={"name": "Каскад-защита", "species": "Кошка", "age_group": "adult"}).json()
    img_path = tmp_path / "l4.png"
    io.imwrite(img_path, synthetic.section("L4_M", "myelin", seed=3)[0])
    s = upload(c, img_path, stain="myelin", project=p["id"]).json()
    job = finished(c, c.post(f"{A}/sections/{s['id']}/process", json={"pipeline": "myelin", "params": {"candidates": 1}}).json()[0]["id"])
    best = job["result"]["level"]
    assert c.put(f"{A}/sections/{s['id']}/conclusion", json={"level": best, "job": job["id"], "base": 0}).status_code == 200
    assert c.delete(f"{A}/projects/{p['id']}?cascade=true").status_code == 204
    assert c.app.state.sections.trashed_conclusion(job["id"]) is True


def test_chunked_upload_status_resync_and_persisted_tasks(live, ws, tmp_path):
    """GET /archive/uploads/{id} возвращает смещение для 409-ресинхронизации, а задачи переживают рестарт."""
    c = live
    p = c.post(f"{A}/projects", json={"name": "Чанк-статус", "species": "Кошка"}).json()
    upload(c, png(tmp_path, "a.png", 1), project=p["id"])
    exp = c.get(f"{A}/archive", params={"project": p["id"]})
    assert exp.status_code == 200
    zbytes = exp.content

    st = c.post(f"{A}/archive/uploads", json={"filename": "a.zip", "size": len(zbytes), "fingerprint": "fp1"}).json()
    uid = st["upload_id"]
    half = len(zbytes) // 2
    assert c.patch(f"{A}/archive/uploads/{uid}?offset=0", content=zbytes[:half]).status_code == 200
    # Повтор со старым offset -> 409, а GET возвращает актуальный offset
    assert c.patch(f"{A}/archive/uploads/{uid}?offset=0", content=zbytes[:half]).status_code == 409
    sync = c.get(f"{A}/archive/uploads/{uid}").json()
    assert sync["offset"] == half and not sync["complete"]
    assert c.patch(f"{A}/archive/uploads/{uid}?offset={half}", content=zbytes[half:]).json()["complete"] is True

    # Запуск preview и проверка сохранения задачи на диск
    t = c.post(f"{A}/archive/uploads/{uid}/run", json={"preview": True, "mode": "merge"}).json()
    tid = t["task_id"]
    for _ in range(80):
        snap = c.get(f"{A}/archive/tasks/{tid}").json()
        if snap["state"] != "running":
            break
        time.sleep(0.05)
    assert snap["state"] == "done"
    task_file = ws / "state" / "staged" / "tasks" / f"{tid}.json"
    assert task_file.is_file()

    # Имитация зависшей running-задачи при рестарте сервера
    saved = json.loads(task_file.read_text(encoding="utf-8"))
    saved["state"] = "running"
    task_file.write_text(json.dumps(saved, ensure_ascii=False), encoding="utf-8")
    with TestClient(create_app(ws, Settings())) as restarted:
        after = restarted.get(f"{A}/archive/tasks/{tid}").json()
        assert after["state"] == "failed" and "перезапущен" in (after["error"] or "")
