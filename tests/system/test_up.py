"""Вся система целиком: настоящие процессы, надзиратель, консоль, режим клиента."""
import json
import os
import subprocess
import sys
import time

import httpx
import psutil
import pytest

from spinalatlas.core.paths import ENV, init_workspace
from tests.system.test_worker import free_port, wait


@pytest.fixture(scope="module")
def system(tmp_path_factory):
    root = tmp_path_factory.mktemp("система")
    ws = init_workspace(root / "Рабочее пространство")
    port, orch = free_port(), free_port()
    (ws / "server.yaml").write_text(f"port: {port}\norchestrator_port: {orch}\ncpu_slots: 1\nnets: false\n", encoding="utf-8")
    env = {**os.environ, ENV: str(ws), "SPINALATLAS_CONFIG": str(root / "config"), "SPINALATLAS_LEARN": str(root / "learn"), "PYTHONIOENCODING": "utf-8"}
    p = subprocess.Popen([sys.executable, "-m", "spinalatlas", "up"], env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    url = f"http://127.0.0.1:{port}"

    def ready():
        assert p.poll() is None, p.stdout.read().decode("utf-8", "replace")
        try:
            return httpx.get(f"{url}/api/v1/status", timeout=2).json()["queue"]["workers"][0]["online"]
        except (httpx.TransportError, KeyError, IndexError, TypeError):
            return False
    wait(ready, 60)
    yield {"p": p, "ws": ws, "url": url, "env": env}
    tree = psutil.Process(p.pid).children(recursive=True)
    p.kill()  # самый грубый случай: надзиратель убит и ничего не успел
    _, alive = psutil.wait_procs(tree, timeout=20)
    assert not alive, f"остались процессы: {alive}"


def cli(system, *args, ok=True, input=None):
    r = subprocess.run([sys.executable, "-m", "spinalatlas", *args], env=system["env"], capture_output=True, input=input, timeout=60)
    text = r.stdout.decode("utf-8") + r.stderr.decode("utf-8")
    assert (r.returncode == 0) == ok, text
    return text


def test_console_runs_job_and_downloads_result(system, tmp_path):
    out = cli(system, "job", "submit", "system.selftest", "-P", "seconds=0.5", "-P", "text=привет", "--wait")
    assert "готова" in out
    job = cli(system, "job", "list").splitlines()[2].split()[0]
    cli(system, "job", "download", job, str(tmp_path / "out"))
    assert (tmp_path / "out" / "out.txt").read_text(encoding="utf-8") == "привет"
    assert "шаг 0" in cli(system, "job", "logs", job)
    assert "проверочная ошибка" in cli(system, "job", "submit", "system.selftest", "-P", "seconds=0", "-P", "fail=true", "--wait", ok=False)
    assert "нет такого типа" in cli(system, "job", "submit", "нет", ok=False)


def test_second_copy_is_refused(system):
    assert "уже запущена" in cli(system, "up", ok=False)


@pytest.mark.parametrize("part", ["server", "orchestrator", "worker"])
def test_killed_part_comes_back_and_job_survives(system, part):
    http = httpx.Client(base_url=system["url"] + "/api/v1", timeout=10)
    j = http.post("/jobs", json={"items": [{"type": "system.selftest", "params": {"seconds": 4}}]}).json()[0]
    wait(lambda: http.get(f"/jobs/{j['id']}").json()["state"] == "running")
    victim = next(c for c in psutil.Process(system["p"].pid).children(recursive=True) if c.cmdline()[-2:] == ["part", part])
    victim.kill()

    def done():
        try:
            d = http.get(f"/jobs/{j['id']}").json()
        except httpx.TransportError:
            return False
        return d if d.get("state") in ("done", "failed") else False
    d = wait(done, 75)
    assert d["state"] == "done", d
    assert d["attempt"] == (2 if part == "worker" else 1)
    assert (system["ws"] / "runs" / j["id"] / "out.txt").exists()


def test_client_copy_shows_remote_server(system, tmp_path):
    port = free_port()
    env = {**system["env"], ENV: str(tmp_path / "клиент")}
    p = subprocess.Popen([sys.executable, "-m", "spinalatlas", "client", "--no-open", "--port", str(port)], env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    try:
        c = httpx.Client(base_url=f"http://127.0.0.1:{port}/api/v1", timeout=15)

        def up():
            try:
                return c.get("/health").json()["mode"] == "client"
            except httpx.TransportError:
                return False
        wait(up, 30)
        assert c.get("/sections").status_code == 409  # сервер ещё не выбран
        assert c.post("/local/connections", json={"url": f"127.0.0.1:{port}"}).status_code == 422  # сам на себя
        r = c.post("/local/connections", json={"url": system["url"], "name": "сервер"})
        assert r.status_code == 201 and "token" not in r.json()
        assert c.get("/sections").json() == [] and c.get("/health").json()["server"]["name"] == "сервер"
        assert len(c.get("/atlas/L4_M/plate").content) > 50_000
        j = c.post("/jobs", json={"items": [{"type": "system.selftest", "params": {"seconds": 0}}]}).json()[0]
        wait(lambda: c.get(f"/jobs/{j['id']}").json()["state"] == "done", 40)
        assert c.post("/remote/worker/lease", json={}).status_code == 404
        assert not (tmp_path / "клиент" / "runs").exists()  # клиент ничего не хранит и не считает
    finally:
        p.kill()
        p.wait()
    assert time


def test_pages_restart_without_stopping_jobs(tmp_path):
    """Так работает «Доступ из сети»: новые настройки принимают только страницы. Адрес здесь прежний, меняется требование входа."""
    ws = init_workspace(tmp_path / "ws")
    port, orch = free_port(), free_port()
    text = f"port: {port}\norchestrator_port: {orch}\ncpu_slots: 1\nnets: false\n"
    (ws / "server.yaml").write_text(text, encoding="utf-8")
    p = subprocess.Popen([sys.executable, "-m", "spinalatlas", "up", "--host", "127.0.0.1"], env={**os.environ, ENV: str(ws), "PYTHONIOENCODING": "utf-8"}, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    c = httpx.Client(base_url=f"http://127.0.0.1:{port}/api/v1", timeout=5)

    def health(k, want):
        try:
            return c.get("/health").json()[k] == want
        except httpx.TransportError:
            return False
    try:
        wait(lambda: health("auth_required", False), 60)
        j = c.post("/jobs", json={"items": [{"type": "system.selftest", "params": {"seconds": 9}}]}).json()[0]
        wait(lambda: c.get(f"/jobs/{j['id']}").json()["state"] == "running", 40)
        (ws / "server.yaml").write_text(text + "auth: true\n", encoding="utf-8")
        (ws / "state" / "server.restart").write_text("{}", encoding="utf-8")
        wait(lambda: health("auth_required", True), 40)
        c.headers["authorization"] = "Bearer " + json.loads((ws / "state" / "secrets.json").read_text(encoding="utf-8"))["internal"]
        d = wait(lambda: (q := c.get(f"/jobs/{j['id']}").json())["state"] in ("done", "failed") and q, 40)
        assert d["state"] == "done" and d["attempt"] == 1  # та же попытка: расчёт ничего не заметил
    finally:
        tree = psutil.Process(p.pid).children(recursive=True)
        p.kill()
        psutil.wait_procs(tree, timeout=20)
