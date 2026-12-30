"""Учебная копия: отдельное рабочее пространство ученика со своей очередью. Запускается по требованию, останавливается сама.

Работает на любой установке, в том числе без сервера и видеокарты. Настоящих данных не видит: у неё своя папка и свои порты.
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import shutil
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path

from ..core.paths import ENV, init_workspace
from ..service import settings
from ..service.launch import READY
from ..worker import process_tree
from .demo_nets import DemoNets

log = logging.getLogger("spinalatlas.learn")
IDLE_S = 30 * 60
LIMIT = 6  # одновременно работающих копий: каждая занимает около 250 МБ памяти


class SandboxError(RuntimeError):
    pass


def _free_ports() -> tuple[int, int]:
    with socket.socket() as a, socket.socket() as b:
        a.bind(("127.0.0.1", 0))
        b.bind(("127.0.0.1", 0))
        return a.getsockname()[1], b.getsockname()[1]


class _Copy:
    def __init__(self, folder: Path):
        self.folder, self.ws = folder, folder / "workspace"
        self.lock = threading.RLock()
        self.process: subprocess.Popen | None = None
        self.url, self.used, self.nets = "", time.monotonic(), None
        self.stage: dict = {"state": "off", "text": "", "unit": None}

    @property
    def alive(self) -> bool:
        return self.process is not None and self.process.poll() is None


class Sandboxes:
    def __init__(self, root: Path, idle_s: float = IDLE_S, limit: int = LIMIT):
        self.root, self.idle_s, self.limit = Path(root), idle_s, limit
        self._copies: dict[str, _Copy] = {}
        self._lock = threading.RLock()
        self._closed = threading.Event()
        threading.Thread(target=self._sweep, daemon=True, name="sandbox-sweep").start()

    def copy(self, learner: str) -> _Copy:
        key = hashlib.sha256(learner.lower().encode()).hexdigest()[:16]
        with self._lock:
            if key not in self._copies:
                self._copies[key] = _Copy(self.root / "training" / key)
            return self._copies[key]

    # --- запуск и остановка ---
    def ensure(self, learner: str) -> _Copy:
        c = self.copy(learner)
        with c.lock:
            c.used = time.monotonic()
            if c.alive:
                return c
            self._room(c)
            for last in (False, True):
                try:
                    self._start(c)
                    return c
                except SandboxError:  # порт мог занять кто-то другой, пока копия запускалась
                    if last:
                        raise
            return c

    def _room(self, new: _Copy) -> None:
        """Если копий уже предельно много, останавливается та, которой дольше всех не пользовались."""
        with self._lock:
            live = sorted((c for c in self._copies.values() if c.alive and c is not new), key=lambda c: c.used)
        if len(live) >= self.limit:
            if time.monotonic() - live[0].used < 120:
                raise SandboxError("сейчас учатся слишком многие: все учебные места заняты, попробуйте через несколько минут")
            self.stop(live[0])

    def _start(self, c: _Copy) -> None:
        init_workspace(c.ws)
        # Порты выдаёт система: копии, запущенные в одну секунду, иначе выбрали бы один и тот же
        port, orch = _free_ports()
        s = settings.Settings(port=port, orchestrator_port=orch, cpu_slots=max(1, min(3, (os.cpu_count() or 2) // 2)), nets=False, training=True)
        settings.save(c.ws, s)
        env = {**os.environ, ENV: str(c.ws), "PYTHONIOENCODING": "utf-8", "PYTHONUNBUFFERED": "1"}
        for k in ("SPINALATLAS_SUPERVISED", "SPINALATLAS_URL", "SPINALATLAS_TOKEN"):
            env.pop(k, None)
        p = process_tree.spawn([sys.executable, "-m", "spinalatlas", "-w", str(c.ws), "launch", "full"], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, env=env, cwd=str(c.folder))
        got: list[dict] = []

        def read():
            for raw in p.stdout:
                text = raw.decode("utf-8", "replace")
                if text.startswith(READY):
                    got.append(json.loads(text[len(READY):]))
        threading.Thread(target=read, daemon=True).start()
        end = time.monotonic() + 45
        while not got and p.poll() is None and time.monotonic() < end:
            time.sleep(0.1)
        if not got:
            process_tree.stop(p)
            raise SandboxError("учебная копия не запустилась; журналы — в папке " + str(c.ws / "state" / "logs"))
        c.process, c.url = p, got[0]["url"]
        c.nets = DemoNets(c.ws, f"http://127.0.0.1:{settings.load(c.ws).orchestrator_port}", self.root)
        c.nets.start()
        log.info("учебная копия запущена: %s", c.url)

    def stop(self, c: _Copy) -> None:
        with c.lock:
            if c.nets:
                c.nets.stopping.set()
                c.nets = None
            p, c.process = c.process, None
            if p is None:
                return
            try:
                p.stdin.close()  # просьба остановиться
                p.wait(6)  # важных данных здесь нет: не успела остановиться сама — будет завершена
            except (subprocess.TimeoutExpired, OSError):
                pass
            process_tree.stop(p)
            c.stage = {"state": "off", "text": "", "unit": None}

    def reset(self, learner: str) -> None:
        """Начать учебную копию заново. Прежняя папка остаётся одна, самая последняя."""
        c = self.copy(learner)
        with c.lock:
            self.stop(c)
            if c.ws.exists():
                old = c.folder / "previous"
                if old.exists():
                    shutil.rmtree(old, ignore_errors=True)  # её создала эта же программа, работа ученика — в более новой
                for n in range(20):
                    try:
                        os.replace(c.ws, old)
                        break
                    except PermissionError:  # Windows отпускает файлы завершённых процессов не сразу
                        if n == 19:
                            raise SandboxError("файлы учебной копии ещё заняты, повторите через минуту") from None
                        time.sleep(0.3)

    def _sweep(self) -> None:
        while not self._closed.wait(min(20.0, max(0.2, self.idle_s / 4))):
            with self._lock:
                copies = list(self._copies.values())
            idle = [c for c in copies if c.alive and c.stage["state"] not in ("starting", "preparing") and time.monotonic() - c.used > self.idle_s and not self._busy(c)]
            if idle:
                log.info("простаивающих учебных копий: %s, останавливаю", len(idle))
                self._stop_all(idle)

    @staticmethod
    def _busy(c: _Copy) -> bool:
        import httpx
        try:
            n = httpx.get(f"{c.url}/api/v1/status", timeout=3).json()["queue"]["counts"]
            return any(n.get(k) for k in ("queued", "running", "waiting"))
        except (httpx.HTTPError, ValueError, KeyError, TypeError):
            return False

    def close(self) -> None:
        self._closed.set()
        with self._lock:
            copies = list(self._copies.values())
        self._stop_all(copies)

    def _stop_all(self, copies: list[_Copy]) -> None:
        every = [threading.Thread(target=self.stop, args=(c,)) for c in copies]
        for t in every:
            t.start()
        for t in every:
            t.join()

    # --- что ученик сделал: видно по запросам, которых по данным не узнать ---
    def note(self, c: _Copy, method: str, path: str) -> None:
        c.used = time.monotonic()
        unit = c.stage.get("unit")
        if not unit or c.stage.get("state") != "ready":
            return
        if method == "GET" and not re.search(r"figure\.svg|\.csv|/animals|/score|/archive|/compare/", path):
            return
        # При сбросе учебной копии действия уходят вместе с прежним рабочим пространством.
        p = c.ws / "state" / "seen.jsonl"
        line = json.dumps({"at": time.time(), "unit": unit, "do": f"{method} {path}"}, ensure_ascii=False) + "\n"
        with c.lock:
            try:
                p.parent.mkdir(parents=True, exist_ok=True)
                if p.exists() and p.stat().st_size > 1_000_000:
                    # Сохраняем свежие записи (включая текущий урок), обрезая старую половину файла.
                    tail = p.read_text(encoding="utf-8", errors="replace").splitlines()[-2000:]
                    tmp = p.with_name(f"seen.{os.getpid()}.{threading.get_ident()}.tmp")
                    tmp.write_text("\n".join(tail) + ("\n" if tail else "") + line, encoding="utf-8")
                    os.replace(tmp, p)
                else:
                    with open(p, "a", encoding="utf-8") as f:
                        f.write(line)
            except OSError:
                pass

    def seen(self, learner: str, unit: str) -> list[str]:
        c = self.copy(learner)
        p = c.ws / "state" / "seen.jsonl"
        with c.lock:
            try:
                rows = [json.loads(t) for t in p.read_text(encoding="utf-8").splitlines() if t.strip()]
            except (OSError, ValueError):
                return []
        return [r["do"] for r in rows if r.get("unit") == unit]
