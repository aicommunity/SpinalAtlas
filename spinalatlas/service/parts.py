"""Точки входа трёх процессов. Каждый останавливается, когда закрывается его стандартный ввод: так он не переживает надзирателя."""
from __future__ import annotations

import logging
import logging.handlers
import os
import signal
import sys
import threading
from pathlib import Path

from .lock import FileLock
from .settings import Settings

SUPERVISED = "SPINALATLAS_SUPERVISED"


def setup_log(workspace: Path, name: str) -> None:
    folder = workspace / "state" / "logs"
    folder.mkdir(parents=True, exist_ok=True)
    f = logging.handlers.RotatingFileHandler(folder / f"{name}.log", maxBytes=5_000_000, backupCount=3, encoding="utf-8")
    form = logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s")
    handlers: list[logging.Handler] = [f]
    if not os.environ.get(SUPERVISED):
        handlers.append(logging.StreamHandler())
    for h in handlers:
        h.setFormatter(form)
    logging.basicConfig(level=logging.INFO, handlers=handlers, force=True)
    logging.getLogger("httpx").setLevel(logging.WARNING)


def on_stop(callback) -> None:
    """callback вызывается при Ctrl+C, SIGTERM и при исчезновении надзирателя."""
    def handler(*_):
        callback()
    signal.signal(signal.SIGINT, handler)
    if hasattr(signal, "SIGTERM"):
        signal.signal(signal.SIGTERM, handler)
    if os.environ.get(SUPERVISED):
        def watch():
            try:
                while sys.stdin.buffer.read(1):
                    pass
            except (OSError, ValueError):
                pass
            callback()
        threading.Thread(target=watch, daemon=True, name="parent-watch").start()


def serve(app, host: str, port: int, **kw) -> None:
    import uvicorn
    server = uvicorn.Server(uvicorn.Config(app, host=host, port=port, log_config=None, access_log=False, timeout_graceful_shutdown=5, **kw))
    server.install_signal_handlers = lambda: None  # type: ignore[attr-defined]
    server.capture_signals = _no_signals  # type: ignore[method-assign]
    on_stop(lambda: setattr(server, "should_exit", True))
    server.run()
    if not server.started:
        raise SystemExit(f"порт {port} занят или недоступен")


def _no_signals():
    from contextlib import nullcontext
    return nullcontext()


def orchestrator(workspace: Path, s: Settings) -> None:
    from ..orchestrator.api import create_app
    setup_log(workspace, "orchestrator")
    with FileLock(workspace / "state" / "orchestrator.lock"):
        serve(create_app(workspace), "127.0.0.1", s.orchestrator_port)


def server(workspace: Path, s: Settings) -> None:
    from ..server.app import create_app
    setup_log(workspace, "server")
    tls = {"ssl_certfile": s.ssl_certfile, "ssl_keyfile": s.ssl_keyfile} if s.ssl_certfile else {}
    serve(create_app(workspace, s), s.host, s.port, **tls)


def worker(workspace: Path | None, s: Settings, url: str | None = None, token: str | None = None, name: str | None = None, verify: bool = True) -> None:
    from platformdirs import user_data_path

    from ..orchestrator.secrets import internal_token
    from ..worker.agent import Agent
    if url:  # чужой сервер: рабочего пространства рядом нет
        state = user_data_path("SpinalAtlas", appauthor=False) / "worker"
        setup_log(state, "worker")
        a = Agent(url, token or "", state, None, name, s.cpu_slots, s.nets, verify, prefix="/api/v1/remote")
    else:
        assert workspace is not None
        state = workspace / "state" / "worker"
        setup_log(workspace, "worker")
        a = Agent(f"http://127.0.0.1:{s.orchestrator_port}", internal_token(workspace), state, workspace, name, s.cpu_slots, s.nets)
    with FileLock(state / "worker.lock"):
        on_stop(a.stop)
        a.run()
