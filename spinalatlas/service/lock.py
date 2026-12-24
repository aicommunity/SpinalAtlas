"""Замок на файле: вторая копия не запустится в том же рабочем пространстве. Снимается сам при гибели процесса."""
from __future__ import annotations

import sys
from pathlib import Path


class Busy(RuntimeError):
    pass


class FileLock:
    def __init__(self, path: Path):
        self.path, self._f = Path(path), None

    def __enter__(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        f = open(self.path, "a+b")
        try:
            if self.path.stat().st_size == 0:
                f.write(b"\0")
                f.flush()
            f.seek(0)
            if sys.platform == "win32":
                import msvcrt
                msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as e:
            f.close()
            raise Busy(f"уже запущено: {self.path}") from e
        self._f = f
        return self

    def __exit__(self, *_):
        f, self._f = self._f, None
        if f is None:
            return
        try:
            f.seek(0)
            if sys.platform == "win32":
                import msvcrt
                msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)
        except OSError:
            pass
        f.close()
