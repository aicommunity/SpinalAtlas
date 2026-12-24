"""Запуск для значка в трее и остановка системы из другого процесса.

Значок читает одну строку «SPINALATLAS_READY<TAB>{json}», открывает адрес и держит стандартный ввод открытым.
Когда ввод закрывается, система останавливается.
"""
from __future__ import annotations

import json
import os
import socket
import sys
import threading
import time
from pathlib import Path

import httpx

from .. import __version__
from .lock import Busy, FileLock

READY = "SPINALATLAS_READY\t"
STOP = "state/up.stop"


def busy(port: int) -> bool:
    with socket.socket() as s:
        try:
            if sys.platform == "win32":
                s.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            else:
                s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            s.bind(("127.0.0.1", port))
        except OSError:
            return True
    return False


def free_from(port: int, taken=()) -> int:
    for p in range(port, port + 50):
        if p not in taken and not busy(p):
            return p
    raise SystemExit(f"нет свободного порта рядом с {port}")


def health(url: str, timeout: float = 2) -> dict | None:
    try:
        r = httpx.get(f"{url}/api/v1/health", timeout=timeout, verify=False)
        d = r.json() if r.status_code == 200 else {}
    except (httpx.HTTPError, ValueError):
        return None
    return d if d.get("service") == "spinalatlas" else None


def say_ready(url: str, external: bool, **more) -> None:
    print(READY + json.dumps({"url": url, "external": external, "version": __version__, **more}, ensure_ascii=False), flush=True)


def on_closed_input(callback) -> None:
    def watch():
        try:
            while os.read(0, 1):  # не sys.stdin: его замок, занятый этим потоком, роняет Python при выходе
                pass
        except OSError:
            pass
        callback()
    threading.Thread(target=watch, daemon=True, name="input-watch").start()


def full(workspace: Path) -> None:
    from . import settings
    from .supervisor import Supervisor
    s = settings.load(workspace)
    try:
        with FileLock(workspace / "state" / "up.lock"):
            pass
    except Busy:  # служба или другой значок: достаточно открыть страницу
        end = time.monotonic() + 60
        while time.monotonic() < end:
            if health(s.url):
                return say_ready(s.url, True)
            time.sleep(0.5)
        raise SystemExit("система уже запущена, но не отвечает; журналы в state/logs") from None
    port = free_from(s.port)
    orch = free_from(s.orchestrator_port, (port,))
    if (port, orch) != (s.port, s.orchestrator_port):  # порт занят другой программой: запоминаем новый, чтобы его нашла и консоль
        s = s.model_copy(update={"port": port, "orchestrator_port": orch})
        settings.save(workspace, s)
    sup = Supervisor(workspace, s)
    on_closed_input(sup.stopping.set)

    def ready(ok: bool) -> None:
        if ok:
            say_ready(s.url, False)
        else:
            print("система не ответила за минуту; журналы в state/logs", file=sys.stderr, flush=True)
            sup.stopping.set()
    sup.run(ready)


def client(port: int = 8430) -> None:
    from ..client.app import create_app
    from . import parts
    d = health(f"http://127.0.0.1:{port}")
    if d and d.get("mode") == "client":
        return say_ready(f"http://127.0.0.1:{port}", True)
    port = free_from(port)
    url = f"http://127.0.0.1:{port}"

    def tell():
        end = time.monotonic() + 60
        while time.monotonic() < end:
            if health(url):
                return say_ready(url, False)
            time.sleep(0.2)
    threading.Thread(target=tell, daemon=True).start()
    parts.serve(create_app(port), "127.0.0.1", port, until_input=True)


def running(workspace: Path) -> bool:
    if not (workspace / "state" / "up.lock").exists():
        return False
    try:
        with FileLock(workspace / "state" / "up.lock"):
            return False
    except Busy:
        return True


def down(workspace: Path, wait_s: float = 45) -> bool:
    """Просит систему этого рабочего пространства остановиться и ждёт. False — не остановилась."""
    if not running(workspace):
        return True
    flag = workspace / STOP
    flag.write_text("", encoding="utf-8")
    end = time.monotonic() + wait_s
    while time.monotonic() < end:
        if not running(workspace):
            flag.unlink(missing_ok=True)
            return True
        time.sleep(0.2)
    return False
