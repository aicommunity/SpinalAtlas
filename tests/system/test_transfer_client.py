import json

import httpx
import pytest

from spinalatlas.client.api import Api, ApiError


def test_client_requires_individual_choices(tmp_path):
    seen = []
    archive = tmp_path / "project.zip"
    archive.write_bytes(b"synthetic upload")
    conflict = {"key": "123", "name": "section"}

    def request(q):
        seen.append(q)
        if q.url.params.get("preview") == "true":
            return httpx.Response(201, json={"conflicts": [conflict]})
        return httpx.Response(201, json={"jobs": 1})

    with Api("http://test") as api:
        api.http.close()
        api.http = httpx.Client(base_url=api.url, transport=httpx.MockTransport(request))
        with pytest.raises(ApiError, match="--preview"):
            api.load(archive)
        with pytest.raises(ApiError):
            api.load(archive, resolutions={"outdated": "incoming"})
        with pytest.raises(ValueError):
            api.load(archive, resolutions={"123": "later"})
        assert api.load(archive, resolutions={"123": "current"}) == {"jobs": 1}
    assert [r.url.params.get("preview") for r in seen] == ["true", "true", "true", None]
    assert json.dumps({"123": "current"}).encode() in seen[-1].content


def test_client_does_not_merge_edits_on_legacy_server(tmp_path):
    archive = tmp_path / "project.zip"
    archive.write_bytes(b"synthetic upload")

    def request(q):
        assert q.url.params["preview"] == "true"
        return httpx.Response(201, json={"sections": [{"state": "known", "marks": ["control"]}], "atlas": []})

    with Api("http://test") as api:
        api.http.close()
        api.http = httpx.Client(base_url=api.url, transport=httpx.MockTransport(request))
        with pytest.raises(ApiError, match="обновите сервер"):
            api.load(archive)


def test_interrupted_export_keeps_previous_copy(tmp_path):
    path = tmp_path / "project.zip"
    path.write_bytes(b"previous")

    def chunks():
        yield b"partial"
        raise httpx.ReadError("stopped")

    with Api("http://test") as api:
        api.http.close()
        api.http = httpx.Client(base_url=api.url, transport=httpx.MockTransport(lambda q: httpx.Response(200, content=chunks())))
        with pytest.raises(httpx.ReadError):
            api.export(["p"], path)
    assert path.read_bytes() == b"previous"
    assert list(tmp_path.iterdir()) == [path]
