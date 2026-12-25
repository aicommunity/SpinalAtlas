"""Надзиратель: запускает оркестратор, сервер и вычислитель и поднимает упавшие."""
from __future__ import annotations

import logging
import os
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path

import httpx

from ..core.paths import ENV
from ..worker import process_tree
from .launch import STOP
from .lock import FileLock
from .parts import SUPERVISED, setup_log
from .settings import Settings, load

log = logging.getLogger("spinalatlas.supervisor")
RESTART = "state/server.restart"  # см. server/network.py
PARTS = ("orchestrator", "server", "worker")


class Supervisor:
    def __init__(self, workspace: Path, s: Settings, parts=PARTS, options: list[str] | None = None):
        self.ws, self.s, self.parts, self.options = workspace, s, parts, options or []
        self.procs: dict[str, subprocess.Popen] = {}
        self.born: dict[str, float] = {}
        self.pause = dict.fromkeys(parts, 1.0)
        self.again: dict[str, float] = {}
        self.stopping = threading.Event()

    def _start(self, name: str) -> None:
        env = {**os.environ, SUPERVISED: "1", ENV: str(self.ws), "PYTHONUNBUFFERED": "1"}
        folder = self.ws / "state" / "logs"
        folder.mkdir(parents=True, exist_ok=True)
        with open(folder / f"{name}.out.txt", "wb") as f:
            self.procs[name] = process_tree.spawn([sys.executable, "-m", "spinalatlas", "part", name, *self.options], stdin=subprocess.PIPE, stdout=f,
                                                  stderr=subprocess.STDOUT, env=env, cwd=str(self.ws))
        self.born[name] = time.monotonic()
        log.info("%s запущен, процесс %s", name, self.procs[name].pid)

    def _stop(self, name: str, wait_s: float) -> None:
        p = self.procs.pop(name, None)
        if p is None:
            return
        try:
            p.stdin.close()  # просьба остановиться
            p.wait(wait_s)
        except (subprocess.TimeoutExpired, OSError):
            log.warning("%s не остановился сам", name)
        process_tree.stop(p)

    def healthy(self, timeout: float = 60) -> bool:
        """Ждёт, пока веб-интерфейс ответит."""
        end = time.monotonic() + timeout
        while time.monotonic() < end and not self.stopping.is_set():
            try:
                if httpx.get(f"{self.s.url}/api/v1/health", timeout=2, verify=False).status_code == 200:
                    return True
            except httpx.TransportError:
                pass
            time.sleep(0.2)
        return False

    def _renew(self) -> None:
        """Страницы перезапускаются с новыми настройками, очередь и расчёты продолжаются."""
        f = self.ws / RESTART
        if not f.exists():
            return
        f.unlink(missing_ok=True)
        try:
            port = self.options[self.options.index("--port") + 1] if "--port" in self.options else None
            self.s = load(self.ws, port=port)
        except ValueError as e:
            log.error("новые настройки не приняты: %s", e)
            return
        # адрес, заданный при запуске ключом, уступает выбранному в интерфейсе; порт остаётся
        o = self.options
        self.options = [v for i, v in enumerate(o) if v != "--host" and (i == 0 or o[i - 1] != "--host")]
        log.info("перезапуск страниц: %s", self.s.host)
        self._stop("server", 12)
        self._start("server")

    def step(self) -> None:
        now = time.monotonic()
        for name in self.parts:
            p = self.procs.get(name)
            if p is not None and p.poll() is None:
                if now - self.born[name] > 60:
                    self.pause[name] = 1.0
                continue
            if p is not None:
                process_tree.stop(p)
                tail = (self.ws / "state" / "logs" / f"{name}.out.txt").read_bytes()[-600:].decode("utf-8", "replace")
                log.error("%s остановился с кодом %s, повтор через %.0f с. %s", name, p.returncode, self.pause[name], tail)
                del self.procs[name]
                self.again[name] = now + self.pause[name]
                self.pause[name] = min(self.pause[name] * 2, 60)
            if now >= self.again.get(name, 0):
                self._start(name)

    def run(self, ready=None) -> None:
        setup_log(self.ws, "supervisor")
        with FileLock(self.ws / "state" / "up.lock"):
            if threading.current_thread() is threading.main_thread():
                signal.signal(signal.SIGINT, lambda *_: self.stopping.set())
                signal.signal(signal.SIGTERM, lambda *_: self.stopping.set())
            flag = self.ws / STOP
            flag.unlink(missing_ok=True)
            (self.ws / RESTART).unlink(missing_ok=True)
            try:
                self.step()
                if ready:
                    threading.Thread(target=lambda: ready(self.healthy()), daemon=True).start()
                while not self.stopping.wait(0.5) and not flag.exists():
                    self._renew()
                    self.step()
            finally:
                # Сначала вычислитель: он ещё может вернуть задачу в очередь
                for name in reversed(self.parts):
                    self._stop(name, 12)
                flag.unlink(missing_ok=True)
