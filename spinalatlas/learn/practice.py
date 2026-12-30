"""Задания с кодом: папка ученика, правка файлов, запуск. Только на машине самого ученика."""
from __future__ import annotations

import hashlib
import os
import shutil
import subprocess
import sys
import threading
import time
import uuid
from pathlib import Path

from ..worker import process_tree
from .catalog import COURSES

EDITABLE = {".py", ".json", ".txt", ".csv", ".md"}
TIMEOUT_S = 900


class PracticeError(ValueError):
    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = status


def _sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


class Practice:
    def __init__(self, root: Path, env: dict[str, str]):
        self.root, self.env = Path(root), env
        self._p: subprocess.Popen | None = None
        self._unit, self._started, self._stopped = "", 0.0, ""
        self._lock = threading.RLock()

    def folder(self, uid: str) -> Path:
        """Папка задания. При первом обращении заполняется заготовкой."""
        p = self.root / "projects" / uid
        if not p.exists():
            shutil.copytree(COURSES / "starters" / uid, p, ignore=shutil.ignore_patterns("__pycache__"))
        return p

    def _file(self, uid: str, name: str) -> Path:
        root = self.folder(uid).resolve()
        p = (root / name).resolve()
        if "\\" in name or ":" in name or not p.is_relative_to(root) or p.suffix not in EDITABLE:
            raise PracticeError("этот файл нельзя открыть", 404)
        return p

    def files(self, uid: str) -> list[dict]:
        root = self.folder(uid)
        return [{"path": p.relative_to(root).as_posix(), "size": p.stat().st_size, "editable": p.suffix in EDITABLE and p.stat().st_size < 400_000}
                for p in sorted(root.rglob("*")) if p.is_file() and "__pycache__" not in p.parts]

    def read(self, uid: str, name: str) -> dict:
        p = self._file(uid, name)
        if not p.is_file():
            raise PracticeError("нет такого файла", 404)
        b = p.read_bytes()
        return {"path": name, "text": b.decode("utf-8", "replace"), "sha": _sha(b)}

    def save(self, uid: str, name: str, text: str, sha: str) -> dict:
        """sha — версия, которую правил ученик. Если файл изменили в другой программе, правка не затирается."""
        with self._lock:
            p = self._file(uid, name)
            if p.exists() and _sha(p.read_bytes()) != sha:
                raise PracticeError("файл изменён в другой программе: откройте его заново", 409)
            tmp = p.with_name(f"{p.name}.{uuid.uuid4().hex[:8]}.tmp")
            try:
                tmp.write_bytes(text.encode("utf-8"))
                os.replace(tmp, p)
            except BaseException:
                tmp.unlink(missing_ok=True)
                raise
            return self.read(uid, name)

    def reset(self, uid: str) -> None:
        """Начать заново. Прежняя папка переименовывается, а не удаляется."""
        with self._lock:
            if self.running and self._unit == uid:
                raise PracticeError("сначала остановите программу", 409)
            p = self.root / "projects" / uid
            if p.exists():
                p.rename(p.with_name(f"{uid}-{time.strftime('%Y%m%d-%H%M%S')}"))
        self.folder(uid)

    # --- запуск ---
    @property
    def running(self) -> bool:
        return self._p is not None and self._p.poll() is None

    def _log(self, uid: str) -> Path:
        return self.root / "logs" / f"{uid}.txt"

    def start(self, uid: str, extra_env: dict[str, str] | None = None) -> None:
        with self._lock:
            if self.running:
                raise PracticeError("программа уже выполняется: дождитесь её или остановите", 409)
            folder = self.folder(uid)
            self._log(uid).parent.mkdir(parents=True, exist_ok=True)
            env = {**os.environ, **self.env, **(extra_env or {}), "PYTHONIOENCODING": "utf-8", "PYTHONUNBUFFERED": "1"}
            with open(self._log(uid), "wb") as f:
                self._p = process_tree.spawn([sys.executable, "main.py"], cwd=str(folder), stdout=f, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, env=env)
            self._unit, self._started, self._stopped = uid, time.monotonic(), ""
            threading.Thread(target=self._watch, args=(self._p,), daemon=True).start()

    def _watch(self, p: subprocess.Popen) -> None:
        try:
            p.wait(TIMEOUT_S)
        except subprocess.TimeoutExpired:
            self._stopped = f"Программа остановлена: работала дольше {TIMEOUT_S // 60} минут."
        process_tree.stop(p)

    def stop(self) -> None:
        with self._lock:
            if self.running:
                self._stopped = "Программа остановлена."
                process_tree.stop(self._p)

    def status(self, uid: str, offset: int = 0) -> dict:
        log, data = self._log(uid), b""
        if log.exists():
            with open(log, "rb") as f:
                f.seek(offset)
                data = f.read(200_000)
        mine = self._unit == uid
        run = mine and self.running
        if run:
            data = data[:data.rfind(b"\n") + 1]
        return {"running": run, "busy": self.running and not mine, "code": self._p.returncode if mine and self._p and not run else None, "note": self._stopped if mine else "",
                "text": data.decode("utf-8", "replace"), "offset": offset + len(data)}
