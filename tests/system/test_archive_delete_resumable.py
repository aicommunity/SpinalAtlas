"""Тесты каскадного удаления проектов, очистки корзины, импорта копией (mode=copy), чанковой возобновляемой загрузки и фоновых задач."""
from __future__ import annotations

import time
from pathlib import Path
from unittest.mock import patch

from fastapi import HTTPException
from fastapi.testclient import TestClient
from typer.testing import CliRunner

from spinalatlas.cli.app import app as cli_app
from spinalatlas.core import io, synthetic
from spinalatlas.core.paths import init_workspace
from spinalatlas.orchestrator.api import create_app as create_orch_app
from spinalatlas.orchestrator.secrets import internal_token
from spinalatlas.server.app import create_app
from spinalatlas.service.settings import Settings
from tests.system.test_server import png, upload

A = "/api/v1"


def _make_pair(root: Path):
    ws = init_workspace(root)
    oc = TestClient(create_orch_app(ws))
    c = TestClient(create_app(ws, Settings(orchestrator_port=1)))
    c.ws = ws  # type: ignore[attr-defined]
    hdr = {"Authorization": f"Bearer {internal_token(ws)}"}

    async def queue(method, path, body=None, params=None):
        r = oc.request(method, path, json=body, params=params, headers=hdr)
        if r.status_code >= 400:
            raise HTTPException(r.status_code, r.json().get("detail", r.text))
        return r.json() if r.content else None

    c.app.state.queue.call = queue
    return oc, c


def test_cascade_project_delete_restore_and_trash_purge(tmp_path):
    oc, c = _make_pair(tmp_path / "ws")
    with oc, c:
        pid = c.post(f"{A}/projects", json={"name": "Кот Удаление", "species": "кошка", "age_group": "adult"}).json()["id"]
        s1 = upload(c, png(tmp_path, "a.png", 10), name="Срез А", project=pid, stain="myelin").json()
        upload(c, png(tmp_path, "b.png", 15), name="Срез Б", project=pid, stain="myelin").json()
        c.put(f"{A}/sections/{s1['id']}/gray", json={"xy": [[0, 0], [10, 0], [10, 10], [0, 10]], "quarter_turns": 0})
        c.post(f"{A}/projects/{pid}/questions/template")

        # Без cascade=true непустой проект по-прежнему защищён 409
        assert c.delete(f"{A}/projects/{pid}").status_code == 409

        # С cascade=true проект и оба среза уходят в корзину единым пакетом
        assert c.delete(f"{A}/projects/{pid}?cascade=true").status_code == 204
        assert c.get(f"{A}/projects").json() == []
        assert c.get(f"{A}/sections").json() == []
        trash = c.get(f"{A}/trash").json()
        assert len(trash) == 1
        assert trash[0]["kind"] == "project" and trash[0]["sections"] == 2

        # Восстановление целиком возвращает проект, оба среза, контур и вопросы
        rest = c.post(f"{A}/trash/{trash[0]['id']}/restore")
        assert rest.status_code == 200, rest.text
        proj = c.get(f"{A}/projects/{pid}").json()
        assert len(proj["sections"]) == 2
        assert c.get(f"{A}/sections/{s1['id']}/gray").json()["revision"] == 1
        assert c.get(f"{A}/projects/{pid}/questions").json()["summary"]["has_questions"] is True

        # Повторное каскадное удаление и окончательная очистка корзины
        assert c.delete(f"{A}/projects/{pid}?cascade=true").status_code == 204
        trash2 = c.get(f"{A}/trash").json()
        assert c.delete(f"{A}/trash/{trash2[0]['id']}").json()["deleted"] == 1
        assert c.get(f"{A}/trash").json() == []

        # Очистка всей корзины целиком
        s3 = upload(c, png(tmp_path, "c.png", 20), name="Срез В", stain="myelin").json()
        assert c.delete(f"{A}/sections/{s3['id']}").status_code == 204
        assert c.delete(f"{A}/trash").json()["deleted"] == 1
        assert c.get(f"{A}/trash").json() == []


def test_archive_import_mode_copy_and_trash_override(tmp_path):
    oc, c = _make_pair(tmp_path / "ws_copy")
    with oc, c:
        pid = c.post(f"{A}/projects", json={"name": "Оригинал", "species": "кошка", "age_group": "adult"}).json()["id"]
        img_path = tmp_path / "m.png"
        io.imwrite(img_path, synthetic.section("L4_M", "myelin", 3)[0])
        sec = upload(c, img_path, name="Срез L4", project=pid, stain="myelin", um_per_px=4.0).json()
        c.put(f"{A}/sections/{sec['id']}/gray", json={"xy": [[0, 0], [20, 0], [20, 20], [0, 20]], "quarter_turns": 0})
        c.post(f"{A}/projects/{pid}/questions/template")
        c.patch(
            f"{A}/projects/{pid}/questions/answers",
            json={"target": sec["uid"], "answers": {"segment": {"answer": "L4", "confidence": "high"}}},
        )
        zip_bytes = c.get(f"{A}/archive", params={"project": pid}).content

        # Импорт того же архива в режиме copy создаёт независимый новый проект
        prev = c.post(
            f"{A}/archive?preview=true",
            files={"file": ("arch.zip", zip_bytes, "application/zip")},
            data={"mode": "copy", "copy_name": "Копия для теста"},
        )
        assert prev.status_code == 201, prev.text
        sid_token = prev.json()["staging_id"]
        assert prev.json()["projects"][0]["name"] == "Копия для теста"
        assert prev.json()["projects"][0]["state"] == "new"

        imp = c.post(
            f"{A}/archive",
            data={"staging_id": sid_token, "mode": "copy", "copy_name": "Копия для теста"},
        )
        assert imp.status_code == 201, imp.text
        new_pid = imp.json()["projects"][0]["id"]
        new_sid = imp.json()["sections"][0]["id"]
        assert new_pid != pid and new_sid != sec["id"]

        new_sec = c.get(f"{A}/sections/{new_sid}").json()
        assert new_sec["uid"] != sec["uid"]
        assert c.get(f"{A}/sections/{new_sid}/gray").json()["revision"] == 1
        q_copy = c.get(f"{A}/projects/{new_pid}/questions").json()
        assert q_copy["sections"][0]["section_uid"] == new_sec["uid"]
        assert q_copy["summary"]["answered_questions"] == 1

        # Если оригинал удалён в корзину: merge возвращает 409, а copy спокойно загружает новый проект!
        assert c.delete(f"{A}/projects/{pid}?cascade=true").status_code == 204
        merge_blocked = c.post(f"{A}/archive?preview=true", files={"file": ("arch.zip", zip_bytes, "application/zip")})
        assert merge_blocked.status_code == 409 and "корзин" in merge_blocked.json()["detail"].lower()

        copy_ok = c.post(
            f"{A}/archive",
            files={"file": ("arch.zip", zip_bytes, "application/zip")},
            data={"mode": "copy", "copy_name": "После корзины"},
        )
        assert copy_ok.status_code == 201, copy_ok.text
        assert copy_ok.json()["projects"][0]["name"] == "После корзины"


def test_chunked_resumable_upload_and_background_tasks(tmp_path):
    oc_src, src = _make_pair(tmp_path / "ws_src")
    oc_dst, dst = _make_pair(tmp_path / "ws_dst")
    with oc_src, src, oc_dst, dst:
        pid = src.post(f"{A}/projects", json={"name": "Крупный проект", "species": "кошка", "age_group": "adult"}).json()["id"]
        upload(src, png(tmp_path, "u1.png", 11), name="Срез 1", project=pid, stain="myelin")
        upload(src, png(tmp_path, "u2.png", 13), name="Срез 2", project=pid, stain="myelin")
        data = src.get(f"{A}/archive", params={"project": pid}).content
        assert len(data) > 100

        fp = f"big.zip:{len(data)}:123456"
        s1 = dst.post(f"{A}/archive/uploads", json={"filename": "big.zip", "size": len(data), "fingerprint": fp})
        assert s1.status_code == 201
        uid = s1.json()["upload_id"]
        assert s1.json()["offset"] == 0 and s1.json()["resumed"] is False

        # Отправляем первую половину
        half = len(data) // 2
        p1 = dst.patch(f"{A}/archive/uploads/{uid}?offset=0", content=data[:half])
        assert p1.status_code == 200 and p1.json()["offset"] == half and p1.json()["complete"] is False

        # Неверное смещение отклоняется с 409
        bad = dst.patch(f"{A}/archive/uploads/{uid}?offset=0", content=data[:10])
        assert bad.status_code == 409

        # Симулируем обрыв/перезагрузку: повторный start_upload с тем же fingerprint возобновляет с half!
        s2 = dst.post(f"{A}/archive/uploads", json={"filename": "big.zip", "size": len(data), "fingerprint": fp})
        assert s2.status_code == 201
        assert s2.json()["upload_id"] == uid and s2.json()["offset"] == half and s2.json()["resumed"] is True

        # Досылаем вторую половину
        p2 = dst.patch(f"{A}/archive/uploads/{uid}?offset={half}", content=data[half:])
        assert p2.status_code == 200 and p2.json()["complete"] is True

        # Фоновый preview
        run_prev = dst.post(f"{A}/archive/uploads/{uid}/run", json={"preview": True, "mode": "merge"})
        assert run_prev.status_code == 202
        tid = run_prev.json()["task_id"]
        for _ in range(100):
            snap = dst.get(f"{A}/archive/tasks/{tid}").json()
            if snap["state"] != "running":
                break
            time.sleep(0.05)
        assert snap["state"] == "done", snap
        assert snap["files_done"] == snap["files_total"] > 0
        assert len(snap["result"]["sections"]) == 2
        # Распакованная папка сохранена для apply без повторной распаковки
        assert (dst.ws / "state" / "staged" / f"{uid}.unpacked" / "index.json").is_file()

        # Фоновый apply по тому же upload_id
        run_app = dst.post(f"{A}/archive/uploads/{uid}/run", json={"preview": False, "mode": "merge"})
        assert run_app.status_code == 202
        tid2 = run_app.json()["task_id"]
        for _ in range(100):
            snap2 = dst.get(f"{A}/archive/tasks/{tid2}").json()
            if snap2["state"] != "running":
                break
            time.sleep(0.05)
        assert snap2["state"] == "done", snap2
        assert len(dst.get(f"{A}/projects").json()) == 1
        assert not (dst.ws / "state" / "staged" / f"{uid}.unpacked").exists()

        # Список задач и скрытие
        tasks = dst.get(f"{A}/archive/tasks").json()
        assert any(t["task_id"] == tid2 for t in tasks)
        assert dst.delete(f"{A}/archive/tasks/{tid2}").status_code == 204


def test_cli_delete_cascade_and_trash_purge(tmp_path):
    oc, c = _make_pair(tmp_path / "ws_cli")
    with oc, c:
        pid = c.post(f"{A}/projects", json={"name": "Кот CLI", "species": "кошка", "age_group": "adult"}).json()["id"]
        upload(c, png(tmp_path, "x.png", 17), name="Срез X", project=pid, stain="myelin")

        class FakeApi:
            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def delete(self, path):
                r = c.delete(f"{A}{path}")
                assert r.status_code < 400, r.text
                return r.json() if r.content else None

        runner = CliRunner()
        with patch("spinalatlas.cli.app._api", return_value=FakeApi()):
            r1 = runner.invoke(cli_app, ["project", "delete", pid, "--cascade"])
            assert r1.exit_code == 0, r1.output
            assert "перенесён в корзину" in r1.output

            r2 = runner.invoke(cli_app, ["trash", "purge", "--all"])
            assert r2.exit_code == 0, r2.output
            assert "удалено из корзины: 1" in r2.output
            assert c.get(f"{A}/trash").json() == []
