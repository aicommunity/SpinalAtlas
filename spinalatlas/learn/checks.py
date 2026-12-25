"""Проверка заданий «сделать в системе». Смотрит на состояние сервера с правами самого ученика."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any, Awaitable, Callable


@dataclass
class World:
    get: Callable[[str], Awaitable[Any]]  # GET к API; None, если такого нет
    root: Path
    learner: str


def line(ok: bool, good: str, bad: str) -> dict:
    return {"ok": bool(ok), "text": good if ok else bad}


async def workspace(w: World) -> list[dict]:
    d = await w.get("/status")
    if d is None:
        return [line(False, "", "Сервер не отвечает. В режиме клиента откройте «Подключения» и добавьте сервер.")]
    q = d.get("queue")
    online = [k for k in (q or {}).get("workers", []) if k["online"]]
    return [line(True, f"Сервер отвечает, версия {d['version']}.", ""),
            line(q is not None, "Очередь расчётов работает.", "Очередь недоступна: проверьте, что запущен оркестратор."),
            line(online, f"Вычислителей на связи: {len(online)}.", "Нет ни одного вычислителя на связи.")]


SYSTEM = {"workspace": workspace}
