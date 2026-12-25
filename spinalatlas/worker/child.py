"""Дочерний процесс одной задачи: python -m spinalatlas.worker.child <spec.json>"""
from __future__ import annotations

import json
import os
import sys
import traceback
from pathlib import Path


def _die_with_parent() -> None:
    """Linux: если вычислитель убит, ядро завершит и задачу. На Windows это делает объект задания."""
    if sys.platform.startswith("linux"):
        import ctypes
        import signal
        parent = os.getppid()
        ctypes.CDLL(None).prctl(1, signal.SIGKILL)
        if os.getppid() != parent:
            os._exit(9)


def main() -> int:
    _die_with_parent()
    from ..core.io import utf8_console
    from ..core.paths import ENV
    utf8_console()
    spec = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
    os.environ[ENV] = spec["workspace"]
    from .. import tasks
    task = tasks.get(spec["type"])
    ctx = tasks.Context(Path(spec["workspace"]), Path(spec["out"]), Path(spec["progress"]))
    answer = Path(spec["answer"])
    try:
        params = task.params.model_validate(spec["params"])
        if task.keep_inputs:
            from ..tasks import inputs
            inputs.record(task, params, ctx)
        result = task.run(params, ctx) or {}
        answer.write_text(json.dumps({"ok": True, "result": result}, ensure_ascii=False, default=float), encoding="utf-8")
        return 0
    except Exception as e:
        traceback.print_exc()
        text = str(e) or type(e).__name__
        answer.write_text(json.dumps({"ok": False, "error": text[:4000]}, ensure_ascii=False), encoding="utf-8")
        return 1


if __name__ == "__main__":
    sys.exit(main())
