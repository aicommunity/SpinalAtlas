"""Описание типа задачи и среда, в которой она выполняется."""
from __future__ import annotations

import json
import os
import time
from dataclasses import dataclass, field
from importlib.metadata import entry_points
from pathlib import Path
from typing import Any, Callable

from pydantic import BaseModel


class TaskCancelled(Exception):
    """Задачу попросили остановиться."""


class Context:
    """Всё, что задача знает об окружении: где рабочее пространство, куда писать и как сообщить о ходе работы."""

    def __init__(self, workspace: Path, out: Path, progress_file: Path | None = None):
        self.workspace, self.out, self._file, self._last = workspace, out, progress_file, 0.0

    def path(self, relative: str) -> Path:
        """Путь внутри рабочего пространства. Выход за его пределы запрещён."""
        p = (self.workspace / relative).resolve()
        if not p.is_relative_to(self.workspace.resolve()):
            raise ValueError(f"путь вне рабочего пространства: {relative}")
        return p

    def say(self, share: float, stage: str) -> None:
        """Доля готовности от 0 до 1 и что делается сейчас."""
        now = time.monotonic()
        if self._file is None or (now - self._last < 0.2 and share < 1):
            return
        self._last = now
        tmp = self._file.with_suffix(".tmp")
        tmp.write_text(json.dumps({"progress": round(min(max(share, 0), 1), 4), "stage": stage}, ensure_ascii=False), encoding="utf-8")
        try:
            os.replace(tmp, self._file)
        except PermissionError:  # Windows: файл в эту секунду читают, сообщим в следующий раз
            pass


def _nothing(params: BaseModel, workspace: Path) -> list[str]:
    return []


@dataclass(frozen=True)
class Task:
    name: str
    title: str
    about: str
    params: type[BaseModel]
    run: Callable[[Any, Context], dict | None]
    # Файлы рабочего пространства, нужные задаче. Вычислитель на другой машине скачает именно их
    inputs: Callable[[Any, Path], list[str]] = field(default=_nothing)
    needs: tuple[str, ...] = ()  # возможности вычислителя, например «nets»
    remote: bool = True  # False — только на машине с рабочим пространством
    timeout_s: int = 6 * 3600
    max_attempts: int = 2
    hidden: bool = False  # не показывать в списке обработки
    keep_inputs: bool = False  # записывать рядом с результатом, из чего он получен: такой расчёт можно повторить


_tasks: dict[str, Task] = {}
_loaded = False


def register(task: Task) -> Task:
    if task.name in _tasks:
        raise ValueError(f"тип задачи уже есть: {task.name}")
    _tasks[task.name] = task
    return task


def _load() -> None:
    global _loaded
    if _loaded:
        return
    _loaded = True
    from . import builtin  # noqa: F401  регистрирует встроенные типы
    for ep in entry_points(group="spinalatlas.tasks"):
        made = ep.load()
        for t in made() if callable(made) else [made]:
            register(t)


def all_tasks() -> dict[str, Task]:
    _load()
    return dict(_tasks)


def get(name: str) -> Task:
    _load()
    if name not in _tasks:
        raise KeyError(f"нет такого типа задачи: {name}")
    return _tasks[name]


def schema(task: Task) -> dict:
    """Описание для интерфейса: форма параметров строится по нему."""
    return {"name": task.name, "title": task.title, "about": task.about, "needs": list(task.needs), "remote": task.remote,
            "hidden": task.hidden, "params": task.params.model_json_schema()}
