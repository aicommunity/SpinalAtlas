"""Запуск для значка в трее, остановка и описания служб. Настоящая установка службы проверяется в приёмке."""
import json
import os
import subprocess
import sys
import threading

import httpx
import psutil
import pytest

from spinalatlas.core.paths import ENV, init_workspace
from spinalatlas.service import launch, manager
from tests.system.test_worker import free_port


def launcher(ws, role="full", env=None):
    p = subprocess.Popen([sys.executable, "-m", "spinalatlas", "launch", role], env={**os.environ, ENV: str(ws), "PYTHONIOENCODING": "utf-8", **(env or {})},
                         stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    lines = []
    t = threading.Thread(target=lambda: lines.append(p.stdout.readline().decode("utf-8")), daemon=True)
    t.start()
    t.join(60)
    assert lines and lines[0].startswith(launch.READY), lines
    return p, json.loads(lines[0][len(launch.READY):])


def test_tray_starts_reuses_and_stops(tmp_path):
    ws = init_workspace(tmp_path / "Рабочая папка")
    port = free_port()
    import socket
    with socket.socket() as taken:  # порт занят другой программой
        taken.bind(("127.0.0.1", port))
        taken.listen()
        (ws / "server.yaml").write_text(f"port: {port}\norchestrator_port: {free_port()}\ncpu_slots: 1\nnets: false\n", encoding="utf-8")
        p, d = launcher(ws)
        assert not d["external"] and not d["url"].endswith(f":{port}")
        assert httpx.get(d["url"] + "/api/v1/health").json()["service"] == "spinalatlas"
        second, d2 = launcher(ws)  # второй значок открывает ту же систему и уходит
        assert d2["external"] and d2["url"] == d["url"] and second.wait(20) == 0
        tree = psutil.Process(p.pid).children(recursive=True)
        p.stdin.close()
        assert p.wait(40) == 0
        assert not psutil.wait_procs(tree, timeout=10)[1]


def test_down_stops_running_system(tmp_path):
    ws = init_workspace(tmp_path)
    (ws / "server.yaml").write_text(f"port: {free_port()}\norchestrator_port: {free_port()}\ncpu_slots: 1\nnets: false\n", encoding="utf-8")
    assert launch.down(ws)  # нечего останавливать
    p, _ = launcher(ws)
    assert launch.running(ws)
    assert launch.down(ws)
    assert p.wait(10) == 0 and not (ws / launch.STOP).exists()


def test_client_launcher(tmp_path):
    p, d = launcher(tmp_path, "client", {"SPINALATLAS_CONFIG": str(tmp_path / "c"), "SPINALATLAS_LEARN": str(tmp_path / "l")})
    assert httpx.get(d["url"] + "/api/v1/health").json()["mode"] == "client"
    assert httpx.get(d["url"] + "/learn").status_code == 200
    p.stdin.close()
    assert p.wait(20) == 0


def test_unit_quotes_odd_paths():
    t = manager.unit_text(manager.Service("spinalatlas", "system", "/home/a b/100% $x", ["-w", "/home/a b/100% $x", "up"]), "/opt/мой venv/bin/python")
    assert 'ExecStart="/opt/мой venv/bin/python" "-m" "spinalatlas" "-w" "/home/a b/100%% $$x" "up"' in t
    assert "WantedBy=default.target" in t and "User=" not in t
    t = manager.unit_text(manager.Service("w", "worker", "/srv", ["worker"], "system", "lab", "/etc/x.env"), "/usr/bin/python3")
    assert "User=lab" in t and "EnvironmentFile=/etc/x.env" in t and "WantedBy=multi-user.target" in t


def test_task_xml_is_valid_and_escaped(monkeypatch):
    import xml.etree.ElementTree as ET
    monkeypatch.setenv("USERDOMAIN", "A&B")
    x = manager.task_xml(manager.Service("spinalatlas", "system", "C:\\Мои <данные> & 1", ["-w", "C:\\Мои <данные> & 1", "up"]), "C:\\Py & co\\python.exe")
    r = ET.fromstring(x.split("\n", 1)[1])
    ns = "{http://schemas.microsoft.com/windows/2004/02/mit/task}"
    assert r.find(f".//{ns}WorkingDirectory").text == "C:\\Мои <данные> & 1"
    assert r.find(f".//{ns}Arguments").text == '-m spinalatlas -w "C:\\Мои <данные> & 1" up'


def test_service_name_is_checked(monkeypatch, tmp_path):
    monkeypatch.setenv("SPINALATLAS_CONFIG", str(tmp_path))
    for bad in ("../x", "A B", "", "x" * 60):
        with pytest.raises(manager.ServiceError):
            manager.load(bad)
    p = manager.worker_env("gpu", "saw_1")
    assert p.read_text(encoding="utf-8") == "SPINALATLAS_WORKER_TOKEN=saw_1\n"
    if os.name == "posix":
        assert p.stat().st_mode & 0o77 == 0


def test_https_server_and_client(tmp_path):
    """Система по HTTPS с самоподписанным сертификатом: клиент отказывается, пока проверка сертификата не отключена."""
    import shutil
    openssl = shutil.which("openssl") or next((p for p in ("C:/Program Files/Git/usr/bin/openssl.exe", "C:/Program Files/Git/mingw64/bin/openssl.exe") if os.path.exists(p)), None)
    if not openssl:
        pytest.skip("нет openssl")
    ws = init_workspace(tmp_path / "ws")
    crt, key = tmp_path / "s.crt", tmp_path / "s.key"
    subprocess.run([openssl, "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-keyout", str(key), "-out", str(crt), "-days", "2", "-subj", "/CN=localhost",
                    "-addext", "subjectAltName=IP:127.0.0.1"], check=True, capture_output=True, env={**os.environ, "MSYS_NO_PATHCONV": "1"})
    (ws / "server.yaml").write_text(f"port: {free_port()}\norchestrator_port: {free_port()}\ncpu_slots: 1\nnets: false\nssl_certfile: '{crt.as_posix()}'\nssl_keyfile: '{key.as_posix()}'\n", encoding="utf-8")
    p, d = launcher(ws)
    try:
        assert d["url"].startswith("https://")
        assert httpx.get(d["url"] + "/api/v1/health", verify=str(crt)).status_code == 200
        env = {**os.environ, "SPINALATLAS_CONFIG": str(tmp_path / "c"), "PYTHONIOENCODING": "utf-8"}
        add = [sys.executable, "-m", "spinalatlas", "connection", "add", d["url"], "--name", "tls"]
        assert subprocess.run(add, env=env, capture_output=True).returncode != 0
        r = subprocess.run([*add, "--insecure"], env=env, capture_output=True)
        assert r.returncode == 0, r.stdout + r.stderr
        r = subprocess.run([sys.executable, "-m", "spinalatlas", "status", "--server", "tls"], env=env, capture_output=True)
        assert r.returncode == 0 and "https://" in r.stdout.decode("utf-8"), r.stderr
    finally:
        p.stdin.close()
        assert p.wait(40) == 0
