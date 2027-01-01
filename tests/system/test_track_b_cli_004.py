"""Системные проверки Track B (0.0.4): чанковая загрузка архивов в CLI Api.load."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from spinalatlas.client.api import Api
from spinalatlas.server.app import create_app
from spinalatlas.service.settings import Settings


class _BridgeHttp:
    """Мост к TestClient с префиксом /api/v1 для проверки spinalatlas.client.api.Api."""

    def __init__(self, tc: TestClient, calls: list[str]) -> None:
        self._tc = tc
        self._calls = calls

    def request(self, method: str, path: str, **kw):
        self._calls.append(f"{method} {path}")
        kw.pop("timeout", None)
        return self._tc.request(method, f"/api/v1{path}", **kw)

    def close(self) -> None:
        pass


def test_cli_api_load_uses_chunked_upload(tmp_path: Path) -> None:
    """При превышении порога Api.load идёт через /archive/uploads и завершает импорт копией."""
    app = create_app(tmp_path / "data", Settings())
    with TestClient(app) as tc:
        proj = tc.post("/api/v1/projects", json={"name": "CLI Chunked"}).json()
        exported = tc.get("/api/v1/archive", params={"project": proj["id"], "runs": "last"})
        assert exported.status_code == 200
        zip_path = tmp_path / "big.zip"
        zip_path.write_bytes(exported.content)
        assert zip_path.stat().st_size > 100

        calls: list[str] = []
        api = Api("http://testserver")
        api.http.close()
        api.http = _BridgeHttp(tc, calls)  # type: ignore[assignment]
        with patch("spinalatlas.client.api._CHUNK_THRESHOLD", 1):
            res = api.load(zip_path, mode="copy", copy_name="CLI Copy")

        assert any(c == "POST /archive/uploads" for c in calls), f"Ожидалась чанковая загрузка, вызовы: {calls}"
        assert any(c.startswith("PATCH /archive/uploads/") for c in calls)
        assert any(c.endswith("/run") for c in calls)
        assert any(c.startswith("GET /archive/tasks/") for c in calls)
        assert res["projects"][0]["name"] == "CLI Copy"
        names = [p["name"] for p in tc.get("/api/v1/projects").json()]
        assert "CLI Copy" in names
