"""Обращения к серверу из консоли и из программ на Python.

    from spinalatlas.client import api
    with api.connect() as s:
        job = s.submit("system.selftest", seconds=1)
        print(s.wait(job["id"])["state"])
"""
from __future__ import annotations

import json
import mimetypes
import os
import tempfile
import time
from pathlib import Path

import httpx

from ..core.paths import workspace
from . import connections

_CHUNK_THRESHOLD = 16 << 20



class ApiError(RuntimeError):
    def __init__(self, message: str, status: int = 0):
        super().__init__(message)
        self.status = status


class Api:
    def __init__(self, url: str, token: str | None = None, verify: bool = True):
        self.url = url
        self.http = httpx.Client(base_url=f"{url}/api/v1", headers={"authorization": f"Bearer {token}"} if token else {}, timeout=httpx.Timeout(120, connect=8), verify=verify)

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.http.close()

    def call(self, method: str, path: str, **kw):
        try:
            r = self.http.request(method, path, **kw)
        except httpx.TransportError as e:
            raise ApiError(f"сервер {self.url} не отвечает. Запустите его командой spinalatlas up") from e
        if r.status_code >= 400:
            try:
                detail = r.json()["detail"]
            except (ValueError, KeyError):
                detail = r.text[:300]
            raise ApiError(detail if isinstance(detail, str) else json.dumps(detail, ensure_ascii=False), r.status_code)
        return r.json() if r.content and r.headers.get("content-type", "").startswith("application/json") else r.content

    def get(self, path: str, **params):
        return self.call("GET", path, params={k: v for k, v in params.items() if v is not None})

    def post(self, path: str, body=None):
        return self.call("POST", path, json=body if body is not None else {})

    def put(self, path: str, body=None):
        return self.call("PUT", path, json=body if body is not None else {})

    def delete(self, path: str):
        return self.call("DELETE", path)

    # --- частые действия ---
    def submit(self, type: str, title: str | None = None, priority: int = 0, **params) -> dict:
        return self.post("/jobs", {"items": [{"type": type, "title": title, "priority": priority, "params": params}]})[0]

    def add_section(self, path: str | Path, **meta) -> dict:
        p = Path(path)
        with open(p, "rb") as f:
            return self.call("POST", "/sections", files={"file": (p.name, f, mimetypes.guess_type(p.name)[0] or "application/octet-stream")},
                             data={"meta": json.dumps(meta, ensure_ascii=False)}, timeout=None)

    def export(self, projects: list[str], out: str | Path, atlas: bool = False, runs: str = "last", about: str = "") -> Path:
        """Проекты и правки атласа одним архивом: его можно загрузить в другую установку."""
        with self.http.stream("GET", "/archive", params={"project": projects, "atlas": atlas, "runs": runs, "about": about}, timeout=None) as r:
            if r.is_error:
                r.read()
                try:
                    detail = r.json().get("detail", r.reason_phrase)
                except ValueError:
                    detail = r.text[:300] or r.reason_phrase
                raise ApiError(detail, r.status_code)
            # Keep the last complete backup if the download is interrupted.
            with tempfile.TemporaryDirectory(dir=Path(out).parent, prefix=".export-") as folder:
                temp = Path(folder) / "download.zip"
                with temp.open("wb") as f:
                    for block in r.iter_bytes(1 << 20):
                        f.write(block)
                temp.replace(out)
        return Path(out)

    def _load_chunked(self, archive_path: Path, *, preview: bool, resolutions: dict[str, str] | None, inspect: str | None, mode: str, copy_name: str | None) -> dict | None:
        """Чанковая возобновляемая загрузка архива с ресинхронизацией 409 и опросом фоновой задачи."""
        st = archive_path.stat()
        fp = f"{archive_path.name}:{st.st_size}:{int(st.st_mtime)}"
        try:
            sess = self.post("/archive/uploads", {"filename": archive_path.name, "size": st.st_size, "fingerprint": fp})
        except ApiError as exc:
            if exc.status in (404, 405):
                return None  # старый сервер без чанкового API
            raise
        uid = sess["upload_id"]
        offset = int(sess["offset"])
        chunk_size = int(sess.get("chunk_size") or (8 << 20))
        with open(archive_path, "rb") as f:
            while offset < st.st_size:
                f.seek(offset)
                block = f.read(chunk_size)
                if not block:
                    break
                for attempt in range(3):
                    try:
                        res = self.call("PATCH", f"/archive/uploads/{uid}", params={"offset": offset}, content=block,
                                        headers={"Content-Type": "application/octet-stream"}, timeout=120)
                        offset = int(res["offset"])
                        break
                    except ApiError as exc:
                        if exc.status == 409 and attempt < 2:
                            synced = self.get(f"/archive/uploads/{uid}")
                            offset = int(synced["offset"])
                            f.seek(offset)
                            block = f.read(chunk_size)
                            if offset >= st.st_size or not block:
                                break
                            continue
                        raise
        body: dict = {"preview": preview, "mode": mode}
        if copy_name:
            body["copy_name"] = copy_name
        if resolutions:
            body["resolutions"] = resolutions
        if inspect:
            body["inspect"] = inspect
        task = self.post(f"/archive/uploads/{uid}/run", body)
        tid = task["task_id"]
        while True:
            snap = self.get(f"/archive/tasks/{tid}")
            if snap["state"] == "done":
                return snap["result"]
            if snap["state"] == "failed":
                raise ApiError(snap.get("error") or "ошибка загрузки архива", int(snap.get("status_code") or 500))
            time.sleep(0.35)

    def load(self, archive: str | Path, *, preview: bool = False, resolutions: dict[str, str] | None = None, inspect: str | None = None, mode: str = "merge", copy_name: str | None = None) -> dict:
        """Preview or import. Each resolution refers to one pair of revisions in the preview."""
        if inspect and not preview:
            raise ValueError("сравнение доступно только при предварительной проверке")
        if resolutions is not None and (preview or not resolutions or any(v not in ("current", "incoming") for v in resolutions.values())):
            raise ValueError("для каждой пары укажите current или incoming при загрузке")
        archive_path = Path(archive)
        if not preview:
            # Older servers silently ignore unknown form fields. Never send a choice to one.
            report = self.load(archive_path, preview=True, mode=mode, copy_name=copy_name)
            if "conflicts" not in report and (resolutions or any(s["state"] == "known" and s["marks"] for s in report["sections"])
                                              or any(a["state"] == "taken" for a in report["atlas"])):
                raise ApiError("обновите сервер перед объединением разметки", 409)
            if set(resolutions or {}) != {c["key"] for c in report.get("conflicts", [])}:
                raise ApiError("проверьте конфликты с --preview и укажите выбор через --resolutions", 409)
        if archive_path.stat().st_size >= _CHUNK_THRESHOLD:
            chunked = self._load_chunked(archive_path, preview=preview, resolutions=resolutions, inspect=inspect, mode=mode, copy_name=copy_name)
            if chunked is not None:
                return chunked
        params = {"preview": True} if preview else {}
        if inspect:
            params["inspect"] = inspect
        data: dict[str, str] = {}
        if resolutions:
            data["resolutions"] = json.dumps(resolutions)
        if mode != "merge":
            data["mode"] = mode
        if copy_name:
            data["copy_name"] = copy_name
        with open(archive_path, "rb") as f:
            return self.call("POST", "/archive", params=params, data=data, files={"file": (archive_path.name, f, "application/zip")}, timeout=None)

    def process(self, section: str, pipeline: str, *, cells: dict | None = None, cells_job: str | None = None, priority: int = 0, **params) -> list[dict]:
        body: dict = {"pipeline": pipeline, "params": {k: v for k, v in params.items() if v is not None}}
        if cells:
            body["cells"] = cells
        if cells_job:
            body["cells_job"] = cells_job
        if priority:
            body["priority"] = priority
        return self.post(f"/sections/{section}/process", body)

    def wait(self, job_id: str, progress=None, timeout: float | None = None) -> dict:
        end = None if timeout is None else time.monotonic() + timeout
        while True:
            j = self.get(f"/jobs/{job_id}")
            if progress:
                progress(j)
            if j["state"] in ("done", "failed", "cancelled"):
                return j
            if end and time.monotonic() > end:
                raise ApiError("время ожидания вышло, задача продолжается")
            time.sleep(0.5)

    def download(self, job_id: str, folder: str | Path) -> list[Path]:
        out = []
        for f in self.get(f"/jobs/{job_id}/files"):
            p = (Path(folder) / f["path"]).resolve()
            if not p.is_relative_to(Path(folder).resolve()):
                raise ApiError("сервер прислал недопустимое имя файла")
            p.parent.mkdir(parents=True, exist_ok=True)
            with self.http.stream("GET", f"/jobs/{job_id}/files/{f['path']}", params={"download": "1"}) as r:
                if r.is_error:
                    r.read()
                    try:
                        detail = r.json().get("detail", r.reason_phrase)
                    except ValueError:
                        detail = r.text[:300] or r.reason_phrase
                    raise ApiError(detail, r.status_code)
                tmp = p.with_name(f"{p.name}.part")
                try:
                    with open(tmp, "wb") as w:
                        for block in r.iter_bytes(1 << 20):
                            w.write(block)
                    tmp.replace(p)
                except BaseException:
                    tmp.unlink(missing_ok=True)
                    raise
            out.append(p)
        return out


def connect(server: str | None = None) -> Api:
    """server — имя подключения или адрес. Без него: сервер этого рабочего пространства, если он здесь, иначе выбранное подключение."""
    if server:
        known = next((s for s in connections.load()["servers"] if server in (s["name"], s["url"])), None)
        return Api(known["url"], known["token"], known["verify"]) if known else Api(connections.normal_url(server))
    if os.environ.get("SPINALATLAS_URL"):  # так курс передаёт свой адрес программам ученика
        return Api(os.environ["SPINALATLAS_URL"], os.environ.get("SPINALATLAS_TOKEN"))
    ws = workspace()
    secrets = ws / "state" / "secrets.json"
    if secrets.is_file():
        from ..service.settings import load
        s = load(ws)
        # Сертификат своего сервера выписан на имя в сети, а обращение идёт на 127.0.0.1
        return Api(s.url, json.loads(secrets.read_text(encoding="utf-8"))["internal"], verify=not s.local and not s.ssl_certfile)
    c = connections.current()
    if c:
        return Api(c["url"], c["token"], c["verify"])
    raise ApiError("не к чему подключиться: запустите spinalatlas up или добавьте сервер командой spinalatlas connect")
