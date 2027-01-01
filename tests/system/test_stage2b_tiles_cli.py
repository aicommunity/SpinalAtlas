"""Тесты этапа 2B: пирамидальные тайлы WSI (>4096 px), размеры страниц атласа и CLI-паритет."""
from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock

import cv2
import numpy as np
from fastapi.testclient import TestClient
from typer.testing import CliRunner

from spinalatlas.cli.app import app as cli_app
from spinalatlas.core.paths import init_workspace
from spinalatlas.server.app import create_app
from spinalatlas.server.atlas_edit import AtlasEdits
from spinalatlas.server.tiles import TILE_SIZE, pyramid_spec
from spinalatlas.service.settings import Settings


def _make_app(ws: Path):
    init_workspace(ws)
    app = create_app(ws, Settings(orchestrator_port=1))

    async def fake_queue(method: str, path: str, body=None, params=None):
        if path == "/sections":
            return {}
        if path.startswith("/jobs") and method == "GET":
            return []
        return {}

    app.state.queue.call = fake_queue
    return app


def test_wsi_pyramid_tiles_12000x9000(tmp_path):
    """Снимок 12000×9000 отдаёт пирамиду 512×512 с кэшем, поворотом и проверкой границ."""
    app = _make_app(tmp_path / "ws")
    # Создаём реальный сжатый PNG 12000×9000 (однородный фон + квадрат в углу — сжимается за <0.5 с в ~150 КБ)
    img = np.full((9000, 12000, 3), 220, dtype=np.uint8)
    img[0:512, 0:512] = (40, 80, 200)
    img[8488:9000, 11488:12000] = (200, 60, 40)
    src = tmp_path / "wsi_12k.png"
    cv2.imwrite(str(src), img)

    spec = pyramid_spec(12000, 9000)
    assert spec["tiled"] is True
    assert spec["max_level"] == 5
    assert spec["levels"][5]["cols"] == 24
    assert spec["levels"][5]["rows"] == 18

    with TestClient(app) as client:
        with src.open("rb") as f:
            r = client.post("/api/v1/sections", files={"file": ("wsi_12k.png", f, "image/png")}, data={"meta": '{"name":"WSI","stain":"myelin"}'})
        assert r.status_code == 201, r.text
        sid = r.json()["id"]

        info = client.get(f"/api/v1/sections/{sid}/tiles/info")
        assert info.status_code == 200
        d = info.json()
        assert d["width"] == 12000 and d["height"] == 9000
        assert d["tiled"] is True and d["max_level"] == 5 and d["tile_size"] == TILE_SIZE

        # Обзорный тайл z=0
        t0 = client.get(f"/api/v1/sections/{sid}/tiles/0/0/0.jpg")
        assert t0.status_code == 200
        assert "max-age=86400" in t0.headers.get("cache-control", "")
        arr0 = cv2.imdecode(np.frombuffer(t0.content, np.uint8), cv2.IMREAD_COLOR)
        assert arr0.shape[1] == d["levels"][0]["width"] and arr0.shape[0] == d["levels"][0]["height"]

        # Краевой тайл 1:1 (z=5, x=23, y=17) -> 12000 - 23*512 = 224 px × 9000 - 17*512 = 296 px
        edge = client.get(f"/api/v1/sections/{sid}/tiles/5/23/17.jpg")
        assert edge.status_code == 200
        arr_edge = cv2.imdecode(np.frombuffer(edge.content, np.uint8), cv2.IMREAD_COLOR)
        assert arr_edge.shape[:2] == (9000 - 17 * 512, 12000 - 23 * 512)
        # Повторный запрос берётся из кэша на диске
        edge2 = client.get(f"/api/v1/sections/{sid}/tiles/5/23/17.jpg")
        assert edge2.status_code == 200 and edge2.content == edge.content

        # Поворот turns=1 меняет ширину и высоту местами
        info_rot = client.get(f"/api/v1/sections/{sid}/tiles/info?turns=1")
        assert info_rot.status_code == 200
        assert info_rot.json()["width"] == 9000 and info_rot.json()["height"] == 12000
        t_rot = client.get(f"/api/v1/sections/{sid}/tiles/0/0/0.jpg?turns=1")
        assert t_rot.status_code == 200

        # Выход за границы пирамиды даёт 404
        assert client.get(f"/api/v1/sections/{sid}/tiles/9/0/0.jpg").status_code == 404
        assert client.get(f"/api/v1/sections/{sid}/tiles/5/24/0.jpg").status_code == 404


def test_atlas_edit_exposes_plate_dimensions(tmp_path):
    """AtlasEdits.get() возвращает реальные plate_width и plate_height без хардкода в UI."""
    ws = tmp_path / "ws"
    init_workspace(ws)
    ed = AtlasEdits(ws).get("L4_M")
    assert ed["plate_width"] > 100 and ed["plate_height"] > 100


def test_cli_parity_commands(monkeypatch, tmp_path):
    """Все новые CLI-команды (process flags, conclusion, revert, series, summary, animals, sources, trash, worker-token)."""
    fake = MagicMock()
    fake.__enter__.return_value = fake
    fake.__exit__.return_value = None
    fake.process.return_value = [{"id": "j1", "title": "Карта", "state": "queued"}]
    fake.put.return_value = {"level": "L4", "job": "j1", "revision": 2, "order": ["s1", "s2"]}
    fake.post.return_value = {"kind": "section", "id": "s1", "name": "gpu1", "token": "saw_secret"}

    def fake_get(path: str, **params):
        if path == "/projects/p1/series":
            return {"rows": [{"section": "s1", "name": "A", "own": "L4", "joint": "L4", "interval": ["L3", "L5"], "accepted": "L4"}], "distance_mm": {"s1": 0.0}}
        if path == "/projects/p1/summary":
            return {"rows": [{"section": "s1", "name": "A", "level": "L4", "stain": "myelin", "gray_mm2": 4.2, "neurons": None}], "excluded": []}
        if path == "/projects/p1/summary.csv":
            return b"section,level\ns1,L4\n"
        if path == "/animals":
            return {"regions": ["DH"], "animals": [{"project": "p1", "name": "Cat1", "animal": "K1", "group": "ctrl", "used": 3, "values": {"DH": {"value": 12.34}}}]}
        if path == "/sources":
            return [{"id": "chat", "title": "ChAT", "species": "кошка", "builtin": True}]
        if path == "/trash":
            return [{"id": "100-s1", "kind": "section", "name": "A", "project": "Cat1"}]
        if path == "/worker-tokens":
            return [{"id": "wt1", "name": "gpu1", "created_by": "admin", "revoked": False}]
        return {}

    fake.get.side_effect = fake_get
    monkeypatch.setattr("spinalatlas.cli.app._api", lambda server: fake)
    runner = CliRunner()

    r = runner.invoke(cli_app, ["section", "process", "s1", "-p", "myelin", "--level-from", "L3", "--level-to", "L6", "--age", "adult", "--contour", "checked", "--priority", "2"])
    assert r.exit_code == 0, r.output
    fake.process.assert_called_once_with("s1", "myelin", cells_job=None, priority=2, level_from="L3", level_to="L6", age_group="adult", contour="checked")

    r = runner.invoke(cli_app, ["section", "conclusion", "s1", "--job", "j1", "--level", "L4", "--note", "ok"])
    assert r.exit_code == 0 and "L4" in r.output
    r = runner.invoke(cli_app, ["section", "conclusion", "s1", "--revoke"])
    assert r.exit_code == 0 and "отозвано" in r.output

    r = runner.invoke(cli_app, ["section", "revert", "s1", "gray"])
    assert r.exit_code == 0
    fake.delete.assert_called_with("/sections/s1/gray")

    r = runner.invoke(cli_app, ["series", "show", "p1"])
    assert r.exit_code == 0 and "L3–L5" in r.output
    r = runner.invoke(cli_app, ["series", "set", "p1", "s1", "s2", "--distance", "s1=0", "--distance", "s2=5.5"])
    assert r.exit_code == 0 and "серия сохранена" in r.output

    r = runner.invoke(cli_app, ["project", "summary", "p1"])
    assert r.exit_code == 0 and "L4" in r.output
    csv_out = tmp_path / "out.csv"
    r = runner.invoke(cli_app, ["project", "summary", "p1", "--csv", str(csv_out)])
    assert r.exit_code == 0 and csv_out.read_text(encoding="utf-8").startswith("section,level")

    r = runner.invoke(cli_app, ["animals", "--metric", "density", "--stain", "myelin"])
    assert r.exit_code == 0 and "12.34" in r.output

    r = runner.invoke(cli_app, ["sources", "list"])
    assert r.exit_code == 0 and "ChAT" in r.output

    r = runner.invoke(cli_app, ["trash", "list"])
    assert r.exit_code == 0 and "100-s1" in r.output
    r = runner.invoke(cli_app, ["trash", "restore", "100-s1"])
    assert r.exit_code == 0 and "восстановлено" in r.output

    r = runner.invoke(cli_app, ["worker-token", "list"])
    assert r.exit_code == 0 and "gpu1" in r.output
    r = runner.invoke(cli_app, ["worker-token", "add", "gpu1"])
    assert r.exit_code == 0 and "saw_secret" in r.output
    r = runner.invoke(cli_app, ["worker-token", "revoke", "wt1"])
    assert r.exit_code == 0 and "отозван" in r.output
