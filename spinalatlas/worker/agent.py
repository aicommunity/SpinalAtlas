"""Агент вычислителя.

Один и тот же код работает рядом с оркестратором (файлы читаются прямо из рабочего пространства) и на другой машине
(входные файлы скачиваются, результат отправляется обратно). Связь с оркестратором может пропадать: расчёт при этом продолжается.
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import platform
import shutil
import socket
import subprocess
import sys
import threading
import time
import uuid
from contextlib import contextmanager
from pathlib import Path

import httpx

from .. import __version__, tasks
from .._build import build
from ..core.paths import ENV, init_workspace, workspace_id
from ..orchestrator.api import PROTOCOL
from . import process_tree

log = logging.getLogger("spinalatlas.worker")
BEAT_S = 1.0
POLL_S = 4.0  # сколько оркестратор держит запрос, пока задач нет; столько же ждёт остановка вычислителя
LEASE_LOST = (404, 409)


class LeaseLost(Exception):
    """Задачу уже отдали другому вычислителю."""


def capabilities() -> tuple[list[str], dict]:
    """Что умеет эта машина. Отвечает сразу: видеокарта выясняется отдельно, см. gpu_info."""
    from ..core import nets
    info = {"python": platform.python_version(), "system": f"{platform.system()} {platform.release()}", "cpus": os.cpu_count(), "version": __version__, "build": build()}
    missing = nets.missing()
    caps = [] if missing else ["nets"]
    info["nets"] = "готовы" if not missing else "нет: " + ", ".join(missing)
    return caps, info


def gpu_info() -> dict:
    """Название видеокарты. В отдельном процессе, чтобы не занимать её память. stdin закрыт: свой вход вычислитель читает в другом потоке."""
    code = "import torch,json;c=torch.cuda.is_available();print(json.dumps({'gpu':torch.cuda.get_device_name(0) if c else None,'torch':torch.__version__}))"
    try:
        r = subprocess.run([sys.executable, "-c", code], stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=600)
        return json.loads(r.stdout.strip().splitlines()[-1])
    except (subprocess.SubprocessError, ValueError, IndexError, OSError) as e:
        log.warning("видеокарта не определена: %s", str(e)[:300])
        return {}


class Agent:
    def __init__(self, url: str, token: str, state: Path, workspace: Path | None = None, name: str | None = None, cpu_slots: int = 2,
                 nets_slot: bool = True, verify: bool | str = True, prefix: str = ""):
        self.state = Path(state)
        self.state.mkdir(parents=True, exist_ok=True)
        self.http = httpx.Client(base_url=url.rstrip("/") + prefix, headers={"authorization": f"Bearer {token}"}, timeout=httpx.Timeout(60, connect=10), verify=verify)
        self.workspace, self.name = workspace, name or socket.gethostname()
        self.cpu_slots, self.nets_slot = max(0, cpu_slots), nets_slot
        self.id, self.local = self._identity(), False
        self.stopping = threading.Event()
        self._lock, self._children = threading.Lock(), {}
        self._cache_lock, self._in_use = threading.Lock(), {}
        shutil.rmtree(self.state / "leases", ignore_errors=True)  # остатки прошлого запуска: их задачи уже вернулись в очередь

    def _identity(self) -> str:
        p = self.state / "worker-id"
        if not p.exists():
            p.write_text(uuid.uuid4().hex, encoding="utf-8")
        return p.read_text(encoding="utf-8").strip()

    # --- связь ---
    def _post(self, path: str, body: dict, patient_s: float = 0) -> dict:
        """Запрос с терпением: при обрыве связи повторяет, пока не выйдет время."""
        end = time.monotonic() + patient_s
        while True:
            try:
                r = self.http.post(path, json=body)
                if r.status_code in (502, 503, 504):
                    raise httpx.TransportError(f"сервер недоступен: {r.status_code}")
            except httpx.TransportError:
                if time.monotonic() >= end:
                    raise
                time.sleep(1)
                continue
            if r.status_code in LEASE_LOST and "/leases/" in path:
                raise LeaseLost(r.text)
            r.raise_for_status()
            return r.json() if r.content else {}

    def register(self, fresh: bool = False) -> None:
        """fresh — вычислитель только что запустился: прежние его задачи никто уже не считает."""
        caps, info = self.found
        answer = self._post("/worker/register", {"worker_id": self.id, "name": self.name, "host": socket.gethostname(), "caps": caps, "info": info,
                                                 "remote": not self.local, "protocol": PROTOCOL, "fresh": fresh})
        local = self.workspace is not None and answer["workspace_id"] is not None and workspace_id(self.workspace) == answer["workspace_id"]
        if local != self.local:
            self.local = local
            self.register()

    # --- работа ---
    def run(self) -> None:
        self.found = capabilities()
        slots = [[] for _ in range(self.cpu_slots)]
        if self.nets_slot and "nets" in self.found[0]:
            slots.append(["nets"])
        if not slots:
            raise RuntimeError("вычислителю нечего делать: нет ни одного места для задач")
        while not self.stopping.is_set():
            try:
                self.register(fresh=True)
                break
            except httpx.TransportError:
                log.info("жду оркестратор")
                self.stopping.wait(1)
        log.info("вычислитель %s готов: %s, %s", self.name, "рядом с данными" if self.local else "удалённый", self.found[1])
        threads = [threading.Thread(target=self._slot, args=(caps,), name=f"slot-{n}", daemon=True) for n, caps in enumerate(slots)]
        for t in threads:
            t.start()
        if "nets" in self.found[0]:
            threading.Thread(target=self._tell_gpu, name="gpu", daemon=True).start()
        while not self.stopping.wait(0.5):
            pass
        for t in threads:
            t.join(timeout=30)

    def _tell_gpu(self) -> None:
        self.found = self.found[0], {**self.found[1], **gpu_info()}
        log.info("видеокарта: %s", self.found[1].get("gpu") or "не используется")
        while not self.stopping.is_set():
            try:
                self.register()
                return
            except httpx.HTTPError:
                self.stopping.wait(5)

    def stop(self) -> None:
        self.stopping.set()

    def _slot(self, caps: list[str]) -> None:
        pause = 1.0
        while not self.stopping.is_set():
            try:
                got = self._post("/worker/lease", {"worker_id": self.id, "caps": caps, "wait_s": POLL_S})
                pause = 1.0
            except httpx.HTTPStatusError as e:
                if e.response.status_code == 404:  # базу оркестратора заменили
                    self.register()
                    continue
                log.error("оркестратор отказал: %s", e.response.text[:300])
                pause = min(pause * 2, 30)
                self.stopping.wait(pause)
                continue
            except httpx.TransportError:
                self.stopping.wait(pause)
                continue
            if got:
                try:
                    self._job(got)
                except LeaseLost:
                    log.warning("задача %s уже у другого вычислителя", got["job"]["id"])
                except Exception as e:
                    log.exception("сбой вычислителя на задаче %s", got["job"]["id"])
                    try:  # не ждать, пока истечёт аренда
                        self._post(f"/worker/leases/{got['lease_id']}/finish", {"ok": False, "error": f"сбой вычислителя: {e}", "retry": True}, 10)
                    except (LeaseLost, httpx.HTTPError):
                        pass

    def _job(self, got: dict) -> None:
        job, lease = got["job"], got["lease_id"]
        tmp = self.state / "leases" / lease
        tmp.mkdir(parents=True)
        base = f"/worker/leases/{lease}"
        log.info("задача %s (%s), попытка %s", job["id"], job["type"], job["attempt"])
        child = None
        try:
            if self.local:
                ws, out = self.workspace, Path(self.workspace) / "runs" / ".work" / lease
            else:
                ws, out = init_workspace(tmp / "ws"), tmp / "out"
                out.mkdir()
                try:
                    with self._transfer_heartbeat(base, "Получение входных файлов"):
                        self._download(base, ws)
                except httpx.HTTPStatusError as e:
                    self._post(f"{base}/finish", {"ok": False, "error": f"не удалось получить входные файлы: {e.response.text[:300]}"}, 60)
                    return
            spec = {"type": job["type"], "params": job["params"], "workspace": str(ws), "out": str(out), "progress": str(tmp / "progress.json"), "answer": str(tmp / "answer.json")}
            (tmp / "spec.json").write_text(json.dumps(spec, ensure_ascii=False), encoding="utf-8")
            env = {**os.environ, ENV: str(ws), "PYTHONIOENCODING": "utf-8", "PYTHONUNBUFFERED": "1"}
            if "nets" not in job["needs"]:  # один поток: быстрее несколько задач сразу, и числа повторяются до последнего знака
                env |= {k: "1" for k in ("OPENBLAS_NUM_THREADS", "OMP_NUM_THREADS", "MKL_NUM_THREADS")}
            with open(tmp / "log.txt", "wb") as f:
                child = process_tree.spawn([sys.executable, "-m", "spinalatlas.worker.child", str(tmp / "spec.json")], stdout=f, stderr=subprocess.STDOUT,
                                           stdin=subprocess.DEVNULL, env=env, cwd=str(tmp))
            verdict = self._watch(child, tmp, base)
            code = child.returncode
            process_tree.stop(child)  # задача могла оставить потомков
            if verdict == "stopped":
                self._post(f"{base}/release", {}, 10)
                return
            if verdict == "lost":
                return
            answer = {}
            if (tmp / "answer.json").exists():
                answer = json.loads((tmp / "answer.json").read_text(encoding="utf-8"))
            if verdict == "cancel":
                end = {"ok": False, "error": "Отменена"}
            elif verdict == "timeout":
                end = {"ok": False, "error": "превышено время, отведённое задаче"}
            elif answer.get("ok"):
                if not self.local:
                    with self._transfer_heartbeat(base, "Передача результатов"):
                        self._upload(base, out)
                end = {"ok": True, "result": answer["result"]}
            elif answer:
                end = {"ok": False, "error": answer["error"]}
            else:
                end = {"ok": False, "error": f"процесс задачи завершился аварийно (код {code})", "retry": True}
            self._post(f"{base}/finish", {**end, "exit_code": code}, 5 if self.stopping.is_set() else 900)
        finally:
            if child is not None:
                process_tree.stop(child)
            shutil.rmtree(tmp, ignore_errors=True)

    def _watch(self, child, tmp: Path, base: str) -> str:
        """Ждёт окончания, передаёт ход и журнал. Возвращает: done, cancel, timeout, lost или stopped."""
        sent, last = 0, None
        while True:
            running = child.poll() is None
            if self.stopping.is_set() and running:
                process_tree.stop(child)
                return "stopped"
            try:
                sent = self._send_log(tmp / "log.txt", base, sent)
                state = _read(tmp / "progress.json") or last or {}
                last = state
                answer = self._post(f"{base}/heartbeat", {"progress": state.get("progress"), "stage": state.get("stage")})
                if not running:
                    return "done"
                for k in ("cancel", "timeout"):
                    if answer.get(k):
                        process_tree.stop(child)
                        self._send_log(tmp / "log.txt", base, sent)
                        return k
            except LeaseLost:
                process_tree.stop(child)
                return "lost"
            except (httpx.TransportError, httpx.HTTPStatusError) as e:
                log.warning("нет связи с оркестратором, расчёт продолжается: %s", e)
                if not running:
                    if self.stopping.is_set():
                        return "done"
                    self.stopping.wait(1)
            if running:
                try:
                    child.wait(BEAT_S)
                except subprocess.TimeoutExpired:
                    pass

    def _send_log(self, path: Path, base: str, sent: int) -> int:
        while True:
            with open(path, "rb") as f:
                f.seek(sent)
                data = f.read(1 << 19)
            if not data:
                return sent
            r = self.http.post(f"{base}/log", params={"offset": sent}, content=data)
            if r.status_code in LEASE_LOST:
                raise LeaseLost(r.text)
            r.raise_for_status()
            sent = r.json()["offset"]

    @contextmanager
    def _transfer_heartbeat(self, base: str, stage: str):
        """Продлевает аренду при долгой пересылке крупных снимков и результатов по сети."""
        done = threading.Event()
        lost = threading.Event()

        def beat() -> None:
            while not done.wait(min(10.0, max(2.0, BEAT_S * 5))):
                if self.stopping.is_set():
                    return
                try:
                    ans = self._post(f"{base}/heartbeat", {"stage": stage}, 10)
                    if ans.get("cancel") or ans.get("timeout"):
                        lost.set()
                        return
                except LeaseLost:
                    lost.set()
                    return
                except (httpx.TransportError, httpx.HTTPStatusError):
                    pass

        t = threading.Thread(target=beat, daemon=True)
        t.start()
        try:
            yield
        finally:
            done.set()
            t.join(timeout=2.0)
        if lost.is_set():
            raise LeaseLost("аренда потеряна во время передачи файлов")

    # --- файлы при работе на другой машине ---
    def _download(self, base: str, ws: Path) -> None:
        cache = self.state / "cache"
        cache.mkdir(exist_ok=True)
        r = self.http.get(f"{base}/inputs")
        r.raise_for_status()
        for f in r.json():
            kept = cache / f["sha256"]
            with self._cache_lock:
                self._in_use[kept] = self._in_use.get(kept, 0) + 1
            try:
                need = True
                with self._cache_lock:
                    need = not (kept.exists() and kept.stat().st_size == f["size"])
                if need:
                    part, h = cache / f"{f['sha256']}.{uuid.uuid4().hex}.part", hashlib.sha256()
                    try:
                        with self.http.stream("GET", f"{base}/input", params={"path": f["path"]}) as s, open(part, "wb") as out:
                            s.raise_for_status()
                            for block in s.iter_bytes(1 << 20):
                                h.update(block)
                                out.write(block)
                        if h.hexdigest() != f["sha256"]:
                            raise RuntimeError(f"файл {f['path']} пришёл повреждённым")
                        with self._cache_lock:
                            os.replace(part, kept)
                    except BaseException:
                        part.unlink(missing_ok=True)
                        raise
                with self._cache_lock:
                    os.utime(kept)
                to = ws / f["path"]
                to.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(kept, to)
            finally:
                with self._cache_lock:
                    left = self._in_use.get(kept, 1) - 1
                    if left <= 0:
                        self._in_use.pop(kept, None)
                    else:
                        self._in_use[kept] = left
        self._trim(cache)

    def _trim(self, cache: Path, limit: int = 5 << 30) -> None:
        """Кэш входных файлов не больше 5 ГБ: первыми уходят давно не нужные."""
        with self._cache_lock:
            entries = []
            for p in cache.iterdir():
                if not p.is_file() or p.name.endswith(".part") or p in self._in_use:
                    continue
                try:
                    st = p.stat()
                    entries.append((st.st_mtime, st.st_size, p))
                except FileNotFoundError:
                    continue
            entries.sort(key=lambda item: item[0], reverse=True)
            total = 0
            for _, size, p in entries:
                total += size
                if total > limit:
                    p.unlink(missing_ok=True)

    def _upload(self, base: str, out: Path) -> None:
        for p in sorted(q for q in out.rglob("*") if q.is_file()):
            h = hashlib.sha256()
            with open(p, "rb") as f:
                while block := f.read(1 << 20):
                    h.update(block)

            def blocks(p=p):
                with open(p, "rb") as f:
                    while block := f.read(1 << 20):
                        yield block
            for n in range(30):
                try:
                    r = self.http.put(f"{base}/output", params={"path": p.relative_to(out).as_posix(), "sha256": h.hexdigest()}, content=blocks())
                    if r.status_code in LEASE_LOST:
                        raise LeaseLost(r.text)
                    r.raise_for_status()
                    break
                except httpx.TransportError:
                    if n == 29:
                        raise
                    time.sleep(2)


def _read(p: Path) -> dict | None:
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def known_tasks() -> list[str]:
    return sorted(tasks.all_tasks())
