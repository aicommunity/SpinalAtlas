"""Оркестратор и вычислитель по-настоящему: HTTP, дочерние процессы, обрывы."""
import socket
import threading
import time

import httpx
import psutil
import pytest
import uvicorn

from spinalatlas.core.paths import init_workspace
from spinalatlas.orchestrator import secrets as tok
from spinalatlas.orchestrator.api import create_app
from spinalatlas.worker.agent import Agent


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class Server:
    def __init__(self, ws, port=None):
        self.ws, self.port = ws, port or free_port()
        self.start()

    def start(self):
        self.app = create_app(self.ws)
        self.u = uvicorn.Server(uvicorn.Config(self.app, host="127.0.0.1", port=self.port, log_level="warning"))
        self.t = threading.Thread(target=self.u.run, daemon=True)
        self.t.start()
        wait(lambda: self.u.started)
        self.url = f"http://127.0.0.1:{self.port}"
        self.http = httpx.Client(base_url=self.url, headers={"authorization": f"Bearer {tok.internal_token(self.ws)}"})

    def stop(self):
        self.u.should_exit = True
        self.t.join(10)
        self.http.close()

    def submit(self, *items):
        r = self.http.post("/jobs", json={"items": list(items)})
        assert r.status_code == 201, r.text
        return r.json()

    def job(self, i):
        return self.http.get(f"/jobs/{i}").json()

    def until(self, i, *states, t=30):
        return wait(lambda: (j := self.job(i))["state"] in states and j, t)


def wait(f, t=20):
    end = time.monotonic() + t
    while time.monotonic() < end:
        if v := f():
            return v
        time.sleep(0.05)
    raise AssertionError("не дождались")


@pytest.fixture
def server(tmp_path):
    s = Server(init_workspace(tmp_path / "Рабочее пространство"))
    yield s
    s.stop()


@pytest.fixture
def agent(server, tmp_path, monkeypatch):
    made = []
    monkeypatch.setattr("spinalatlas.worker.agent.capabilities", lambda: ([], {}))
    monkeypatch.setattr("spinalatlas.worker.agent.POLL_S", 0.3)

    def make(local=True, token=None, name="а", slots=1):
        a = Agent(server.url, token or tok.internal_token(server.ws), tmp_path / f"state-{name}", server.ws if local else None, name, slots, False)
        a.t = threading.Thread(target=a.run, daemon=True)
        a.t.start()
        made.append(a)
        return a
    yield make
    for a in made:
        a.stop()
    for a in made:
        a.t.join(15)


def quick(**p):
    return {"type": "system.selftest", "params": {"seconds": 0.3, **p}}


def test_local_worker_runs_chain(server, agent):
    agent()
    a, b = server.submit(quick(text="первый"), {**quick(copy_input="@0/out.txt"), "after": [0]})
    done = server.until(b["id"], "done", "failed")
    assert done["state"] == "done", done["error"]
    assert done["result"]["input_bytes"] == len("первый".encode()) and done["progress"] == 1
    assert (server.ws / "runs" / a["id"] / "out.txt").read_text(encoding="utf-8") == "первый"
    assert "шаг 0" in server.http.get(f"/jobs/{b['id']}/log").json()["text"]


def test_remote_worker_downloads_inputs_and_uploads_result(server, agent):
    t = server.http.post("/worker-tokens", json={"name": "другая машина"}).json()
    agent(local=False, token=t["token"], name="удалённый")
    (server.ws / "images" / "срез.bin").write_bytes(b"x" * 3_000_000)
    j, = server.submit(quick(copy_input="images/срез.bin", text="итог"))
    done = server.until(j["id"], "done", "failed")
    assert done["state"] == "done", done["error"]
    assert done["result"]["input_bytes"] == 3_000_000 and (server.ws / "runs" / j["id"] / "out.txt").read_text(encoding="utf-8") == "итог"
    assert server.http.get("/status").json()["workers"][0]["remote"]


def test_failure_is_reported_with_log(server, agent):
    agent()
    j, = server.submit(quick(fail=True))
    bad = server.until(j["id"], "failed")
    assert "проверочная ошибка" in bad["error"] and bad["attempt"] == 1  # ошибка расчёта повторится, поэтому второй попытки нет
    assert "Traceback" in server.http.get(f"/jobs/{j['id']}/log").json()["text"]


def children():
    return [p for p in psutil.Process().children(recursive=True) if any("spinalatlas.worker.child" in c for c in p.cmdline())]


def test_cancel_stops_process(server, agent):
    agent()
    j, = server.submit(quick(seconds=120))
    wait(lambda: server.job(j["id"])["progress"] > 0 and children())
    server.http.post(f"/jobs/{j['id']}/cancel")
    server.until(j["id"], "cancelled", t=10)
    wait(lambda: not children(), 5)
    wait(lambda: not list((server.ws / "runs" / ".work").iterdir()), 10)  # папку исполнитель убирает уже после процесса
    assert not (server.ws / "runs" / j["id"]).exists()


def test_crashed_process_is_retried(server, agent):
    agent()
    j, = server.submit(quick(seconds=3))
    for p in wait(children):
        p.kill()
    done = server.until(j["id"], "done", "failed")
    assert done["state"] == "done" and done["attempt"] == 2


def test_orchestrator_restart_does_not_interrupt_job(server, agent):
    agent()
    j, = server.submit(quick(seconds=4))
    pids = {p.pid for p in wait(children)}
    server.stop()
    time.sleep(1)
    assert pids <= {p.pid for p in children()}  # расчёт идёт и без оркестратора
    server.start()
    done = server.until(j["id"], "done", "failed")
    assert done["state"] == "done" and done["attempt"] == 1


def test_stopped_worker_returns_job(server, agent):
    a = agent()
    j, = server.submit(quick(seconds=60))
    wait(children)
    a.stop()
    back = server.until(j["id"], "queued")
    assert back["attempt"] == 0 and not children()


def test_tokens(server, agent):
    t = server.http.post("/worker-tokens", json={"name": "x"}).json()
    c = httpx.Client(base_url=server.url, headers={"authorization": f"Bearer {t['token']}"})
    assert c.get("/jobs").status_code == 403  # вычислителю чужие задачи не видны
    reg = {"worker_id": "abcdefgh", "name": "n", "host": "h", "caps": []}
    assert c.post("/worker/register", json=reg).status_code == 200
    server.http.delete(f"/worker-tokens/{t['id']}")
    assert c.post("/worker/register", json=reg).status_code == 401
    assert httpx.get(f"{server.url}/jobs").status_code == 401 and httpx.get(f"{server.url}/health").status_code == 200
    assert t["token"] not in str(server.http.get("/worker-tokens").json())


def test_worker_own_failure_returns_job_at_once(server, agent, monkeypatch):
    """Сбой самого вычислителя, а не расчёта: задача сразу уходит на вторую попытку."""
    from spinalatlas.worker import process_tree
    real, calls = process_tree.spawn, []

    def spawn(*a, **kw):
        calls.append(1)
        if len(calls) == 1:
            raise OSError("нет памяти")
        return real(*a, **kw)
    monkeypatch.setattr("spinalatlas.worker.agent.process_tree.spawn", spawn)
    agent()
    j, = server.submit(quick())
    done = server.until(j["id"], "done", "failed", t=15)
    assert done["state"] == "done" and done["attempt"] == 2
