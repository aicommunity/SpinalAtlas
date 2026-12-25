"""Проекты: работа со срезами одного животного. Файл projects/<id>/project.json; сами срезы остаются в images/.

Срез знает свой проект (поле project в section.json), поэтому перенос между проектами не двигает файлов.
"""
from __future__ import annotations

import json
import os
import threading
import time
from pathlib import Path
from typing import Literal, Optional

from pydantic import BaseModel, ConfigDict, Field

from .sections import ID, SectionError, Sections, slug, write_json

NO_ANIMAL = "Без животного"


class ProjectMeta(BaseModel):
    """Неизвестное остаётся пустым. stain, um_per_px и quarter_turns подставляются в новые срезы."""
    model_config = ConfigDict(extra="forbid")
    name: str = Field(..., min_length=1, max_length=120)
    animal: str = Field("", max_length=80)
    group: str = Field("", max_length=80)
    sex: Literal["", "female", "male"] = ""
    age: str = Field("", max_length=80)
    protocol: str = Field("", max_length=4000)
    note: str = Field("", max_length=4000)
    stain: Literal["", "myelin", "neun", "other"] = ""
    um_per_px: Optional[float] = Field(None, gt=0)
    quarter_turns: int = Field(0, ge=0, le=3)


class Projects:
    def __init__(self, workspace: Path, sections: Sections):
        self.root, self.sections, self._lock = workspace / "projects", sections, threading.RLock()
        self.adopt(workspace)

    def adopt(self, workspace: Path) -> int:
        """Срезы, загруженные до появления проектов, расходятся по проектам своих животных. Прежние описания сохраняются."""
        old = [s for s in self.sections.all() if not s.get("project")]
        if not old:
            return 0
        backup = workspace / "state" / "backup" / f"sections-{time.strftime('%Y%m%d-%H%M%S')}.json"
        write_json(backup, {s["id"]: json.loads((self.sections.root / s["id"] / "section.json").read_text(encoding="utf-8")) for s in old})
        for s in reversed(old):  # от старых к новым: порядок проектов совпадёт с порядком загрузки
            self.sections.move(s["id"], self.for_animal(s.get("animal", ""), s["created_by"], s["created_at"])["id"])
        return len(old)

    def folder(self, pid: str) -> Path:
        p = self.root / pid
        if not ID.match(pid) or not (p / "project.json").is_file():
            raise SectionError("нет такого проекта", 404)
        return p

    def get(self, pid: str) -> dict:
        return {**json.loads((self.folder(pid) / "project.json").read_text(encoding="utf-8")), "id": pid}

    def all(self) -> list[dict]:
        found = [self.get(p.parent.name) for p in self.root.glob("*/project.json") if ID.match(p.parent.name)]
        return sorted(found, key=lambda d: d["created_at"], reverse=True)

    def add(self, meta: ProjectMeta, author: str, created_at: float | None = None) -> dict:
        with self._lock:
            name = meta.name.strip()
            if not name:
                raise SectionError("у проекта должно быть название", 422)
            if any(p["name"].casefold() == name.casefold() for p in self.all()):
                raise SectionError(f"проект «{name}» уже есть", 409)
            base, n = slug(name), 2
            pid = base
            while (self.root / pid).exists():
                pid, n = f"{base}-{n}", n + 1
            write_json(self.root / pid / "project.json", {**meta.model_dump(), "name": name, "created_by": author, "created_at": created_at or time.time()})
            return self.get(pid)

    def for_animal(self, animal: str, author: str, created_at: float | None = None) -> dict:
        """Проект этого животного; если его ещё нет — новый."""
        animal = animal.strip()
        with self._lock:
            for p in self.all():
                if p["animal"].casefold() == animal.casefold() and (animal or p["name"] == NO_ANIMAL):
                    return p
            return self.add(ProjectMeta(name=animal or NO_ANIMAL, animal=animal), author, created_at)

    def update(self, pid: str, meta: ProjectMeta) -> dict:
        with self._lock:
            old = self.get(pid)
            if any(p["id"] != pid and p["name"].casefold() == meta.name.strip().casefold() for p in self.all()):
                raise SectionError(f"проект «{meta.name.strip()}» уже есть", 409)
            old.pop("id")
            write_json(self.folder(pid) / "project.json", {**old, **meta.model_dump(), "name": meta.name.strip()})
            return self.get(pid)

    def series(self, pid: str) -> dict:
        """Порядок срезов вдоль мозга: от ростральных к каудальным."""
        p = self.folder(pid) / "series.json"
        return json.loads(p.read_text(encoding="utf-8")) if p.is_file() else {"order": [], "revision": 0}

    def save_series(self, pid: str, order: list[str], author: str, base: int | None) -> dict:
        with self._lock:
            old = self.series(pid)
            if old["revision"] != (base or 0):
                raise SectionError("порядок срезов за это время изменил другой человек: откройте серию заново", 409)
            new = {"order": order, "author": author, "updated_at": time.time(), "revision": old["revision"] + 1}
            if old["order"]:  # прежние порядки остаются рядом
                write_json(self.folder(pid) / "history" / f"series-{old['revision']:04d}.json", old)
            write_json(self.folder(pid) / "series.json", new)
            return new

    def delete(self, pid: str) -> None:
        with self._lock:
            folder = self.folder(pid)
            n = sum(s["project"] == pid for s in self.sections.all())
            if n:
                raise SectionError(f"в проекте ещё есть срезы ({n}): сначала перенесите их или удалите", 409)
            trash = self.sections.ws / "state" / "trash" / f"{int(time.time())}-project-{pid}"
            trash.parent.mkdir(parents=True, exist_ok=True)
            os.replace(folder, trash)
