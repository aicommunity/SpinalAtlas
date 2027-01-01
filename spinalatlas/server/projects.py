"""Проекты: работа со срезами одного животного. Файл projects/<id>/project.json; сами срезы остаются в images/.

Срез знает свой проект (поле project в section.json), поэтому перенос между проектами не двигает файлов.
"""
from __future__ import annotations

import json
import os
import shutil
import sys
import time
import uuid
from pathlib import Path
from typing import Literal, Optional

from pydantic import BaseModel, ConfigDict, Field

from . import questions as qmod
from .sections import ID, SectionError, Sections, identity, slug, write_json

NO_ANIMAL = "Без животного"
AGES = ("adult", "young")  # возраст, который меняет расчёт


def series_distances(saved: dict, uids: dict[str, str]) -> dict[str, float]:
    """Keep measured coordinates tied to the same sections across moves, restores and imports."""
    data = saved.get("distance_mm", {})
    ids = saved.get("distance_uids", {})
    if not isinstance(data, dict) or not isinstance(ids, dict):
        raise SectionError("неверные данные расстояний в серии", 422)
    if any(type(v) not in (int, float) or not 0 <= v <= sys.float_info.max for v in data.values()):
        raise SectionError("нужны неотрицательные конечные расстояния в миллиметрах", 422)
    return {i: round(float(data[i]), 4) for i in saved["order"] if i in data and i in uids and ids.get(i) == uids[i]}


class ProjectMeta(BaseModel):
    """Неизвестное остаётся пустым. stain, um_per_px и quarter_turns подставляются в новые срезы.

    age_group: adult — взрослое, young — детёныш, unknown — спросили, но не знают, пусто — не спрашивали. age — точный возраст словами, для людей.
    """
    model_config = ConfigDict(extra="forbid")
    name: str = Field(..., min_length=1, max_length=120)
    animal: str = Field("", max_length=80)
    species: str = Field("", max_length=80)
    group: str = Field("", max_length=80)
    sex: Literal["", "female", "male"] = ""
    age_group: Literal["", "unknown", "adult", "young"] = ""
    age_days: Optional[int] = Field(None, ge=0, le=7300)
    age: str = Field("", max_length=80)
    protocol: str = Field("", max_length=4000)
    note: str = Field("", max_length=4000)
    stain: Literal["", "myelin", "neun", "other"] = ""
    um_per_px: Optional[float] = Field(None, gt=0)
    quarter_turns: int = Field(0, ge=0, le=3)


class Projects:
    def __init__(self, workspace: Path, sections: Sections):
        self.root, self.sections, self._lock = workspace / "projects", sections, sections.lock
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
        data = json.loads((self.folder(pid) / "project.json").read_text(encoding="utf-8"))
        return {**data, "uid": identity("project", pid, data), "id": pid}

    def all(self) -> list[dict]:
        found = [self.get(p.parent.name) for p in self.root.glob("*/project.json") if ID.match(p.parent.name)]
        return sorted(found, key=lambda d: d["created_at"], reverse=True)

    def add(self, meta: ProjectMeta, author: str, created_at: float | None = None, *, uid: str | None = None) -> dict:
        with self._lock:
            name = meta.name.strip()
            if not name:
                raise SectionError("у проекта должно быть название", 422)
            if any(p["name"].casefold() == name.casefold() for p in self.all()):
                raise SectionError(f"проект «{name}» уже есть", 409)
            uid = identity("project", "", {"uid": uid or uuid.uuid4().hex})
            if any(p["uid"] == uid for p in self.all()):
                raise SectionError("этот проект уже есть", 409)
            reserved = set()
            for f in (self.sections.ws / "state" / "trash").glob("*-project-*/project.json"):
                key = f.parent.name.partition("-project-")[2]
                reserved.add(key)
                if identity("project", key, json.loads(f.read_text(encoding="utf-8"))) == uid:
                    raise SectionError("проект в корзине: сначала восстановите его", 409)
            base, n = slug(name), 2
            pid = base
            while pid in reserved or (self.root / pid).exists():
                pid, n = f"{base}-{n}", n + 1
            write_json(self.root / pid / "project.json", {**meta.model_dump(), "name": name, "uid": uid, "created_by": author, "created_at": created_at or time.time()})
            return self.get(pid)

    def for_animal(self, animal: str, author: str, created_at: float | None = None) -> dict:
        """Проект этого животного; если его ещё нет — новый."""
        animal = animal.strip()
        with self._lock:
            for p in self.all():
                if p["animal"].casefold() == animal.casefold() and (animal or p["name"] == NO_ANIMAL):
                    return p
            # в «Без животного» лежат срезы разных животных: одного возраста у них нет, и спрашивать о нём незачем
            return self.add(ProjectMeta(name=animal or NO_ANIMAL, animal=animal, age_group="" if animal else "unknown"), author, created_at)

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

    def questions(self, pid: str) -> dict:
        """Вопросы к эксперту и сохранённые ответы по проекту."""
        return qmod.load(self.folder(pid))

    def save_questions(self, pid: str, body: qmod.QuestionsBody, author: str) -> dict:
        with self._lock:
            return qmod.save(self.folder(pid), body, author)

    def answer_questions(self, pid: str, patch: qmod.AnswerPatch, author: str) -> dict:
        with self._lock:
            return qmod.patch_answers(self.folder(pid), patch, author)

    def init_questions(self, pid: str, author: str, overwrite: bool = False) -> dict:
        with self._lock:
            folder = self.folder(pid)
            cur = qmod.load(folder)
            if cur["revision"] > 0 and not overwrite and qmod.summary(cur)["has_questions"]:
                return cur
            proj = self.get(pid)
            secs = self.sections.by_project(pid)
            tpl = qmod.default_template(proj, secs)
            tpl.base = cur["revision"]
            return qmod.save(folder, tpl, author)

    def save_series(self, pid: str, order: list[str], author: str, base: int | None, *,
                    distance_mm: dict[str, float] | None = None, uids: dict[str, str] | None = None) -> dict:
        with self._lock:
            old = self.series(pid)
            if old["revision"] != (base or 0):
                raise SectionError("порядок срезов за это время изменил другой человек: откройте серию заново", 409)
            new = {"order": order, "author": author, "updated_at": time.time(), "revision": old["revision"] + 1}
            # An order-only editor must not erase the coordinates of the retained sections.
            if uids is None:
                uids = {i: self.sections.get(i)["uid"] for i in order}
            if distance_mm is None:
                distance_mm = series_distances(old, uids)
            new["distance_mm"] = {i: distance_mm[i] for i in order if i in distance_mm}
            new["distance_uids"] = {i: uids[i] for i in new["distance_mm"]}
            if old["order"]:  # прежние порядки остаются рядом
                write_json(self.folder(pid) / "history" / f"series-{old['revision']:04d}.json", old)
            write_json(self.folder(pid) / "series.json", new)
            return new

    def delete(self, pid: str, *, cascade: bool = False) -> None:
        with self._lock:
            folder = self.folder(pid)
            secs = self.sections.by_project(pid)
            if secs and not cascade:
                raise SectionError(f"в проекте ещё есть срезы ({len(secs)}): сначала перенесите их или удалите", 409)
            trash_root = self.sections.ws / "state" / "trash"
            trash_root.mkdir(parents=True, exist_ok=True)
            stamp = int(time.time())
            trash = trash_root / f"{stamp}-project-{pid}"
            n = 2
            while trash.exists():
                trash = trash_root / f"{stamp + n}-project-{pid}"
                n += 1
            os.replace(folder, trash)
            if secs:
                sec_root = trash / "sections"
                sec_root.mkdir(parents=True, exist_ok=True)
                for s in secs:
                    sid = s["id"]
                    s_dir = sec_root / sid
                    s_dir.mkdir(parents=True, exist_ok=True)
                    src_img = self.sections.root / sid
                    if src_img.exists():
                        os.replace(src_img, s_dir / "image")
                    src_ann = self.sections.ws / "annotations" / sid
                    if src_ann.exists():
                        os.replace(src_ann, s_dir / "annotations")
                    self.sections._invalidate(sid)
                    shutil.rmtree(self.sections.thumbs / sid, ignore_errors=True)

    # --- корзина ---
    def trash(self) -> list[dict]:
        out = []
        for p in sorted((self.sections.ws / "state" / "trash").glob("*"), reverse=True):
            when, _, rest = p.name.partition("-")
            file, kind = (p / "project.json", "project") if (p / "project.json").is_file() else (p / "image" / "section.json", "section")
            if not when.isdigit() or not file.is_file():
                continue
            d = json.loads(file.read_text(encoding="utf-8"))
            home = self.root / d.get("project", "") / "project.json" if kind == "section" and d.get("project") else None
            sec_count = len(list((p / "sections").glob("*/image/section.json"))) if kind == "project" and (p / "sections").is_dir() else 0
            out.append({"id": p.name, "kind": kind, "name": d["name"], "at": int(when),
                        "project": json.loads(home.read_text(encoding="utf-8"))["name"] if home and home.is_file() else None,
                        "sections": sec_count})
        return out

    def restore(self, item: str, author: str) -> dict:
        """Возвращает срез или проект (вместе со срезами, если удалялся целиком) на прежнее место."""
        with self._lock:
            row = next((r for r in self.trash() if r["id"] == item), None)
            if row is None:
                raise SectionError("в корзине этого нет", 404)
            p, rest = self.sections.ws / "state" / "trash" / item, item.partition("-")[2]
            if row["kind"] == "project":
                pid = rest.removeprefix("project-")
                if (self.root / pid).exists() or any(q["name"].casefold() == row["name"].casefold() for q in self.all()):
                    raise SectionError(f"проект «{row['name']}» уже есть: переименуйте его, чтобы вернуть удалённый", 409)
                bundled = sorted((p / "sections").glob("*/image/section.json")) if (p / "sections").is_dir() else []
                os.replace(p, self.root / pid)
                restored_sec_dir = self.root / pid / "sections"
                if bundled and restored_sec_dir.is_dir():
                    for sec_json in sorted(restored_sec_dir.glob("*/image/section.json")):
                        s_box = sec_json.parents[1]
                        orig_sid = s_box.name
                        d = json.loads(sec_json.read_text(encoding="utf-8"))
                        sid, n = orig_sid, 2
                        while (self.sections.root / sid).exists() or (self.sections.ws / "annotations" / sid).exists():
                            sid, n = f"{orig_sid}-{n}", n + 1
                        if sid != orig_sid and "uid" not in d:
                            d["uid"] = identity("section", orig_sid, d)
                            write_json(sec_json, d)
                        d["project"] = pid
                        write_json(sec_json, d)
                        os.replace(s_box / "image", self.sections.root / sid)
                        if (s_box / "annotations").exists():
                            os.replace(s_box / "annotations", self.sections.ws / "annotations" / sid)
                        self.sections._invalidate(sid)
                    shutil.rmtree(restored_sec_dir, ignore_errors=True)
                return {"kind": "project", "id": pid}
            d = json.loads((p / "image" / "section.json").read_text(encoding="utf-8"))
            if same := next((s for s in self.sections.all() if s["sha256"] == d["sha256"] and s["project"] == d.get("project", "")), None):
                raise SectionError(f"этот снимок снова загружен: «{same['name']}»", 409)
            sid, n = rest, 2
            while (self.sections.root / sid).exists() or (self.sections.ws / "annotations" / sid).exists():
                sid, n = f"{rest}-{n}", n + 1
            if sid != rest and "uid" not in d:
                d["uid"] = identity("section", rest, d)
                write_json(p / "image" / "section.json", d)
            os.replace(p / "image", self.sections.root / sid)
            try:
                if (p / "annotations").exists():
                    os.replace(p / "annotations", self.sections.ws / "annotations" / sid)
            except OSError:
                os.replace(self.sections.root / sid, p / "image")
                raise
            self.sections._invalidate(sid)
            if not list(p.iterdir()):
                p.rmdir()
            if not (self.root / d.get("project", "") / "project.json").is_file() or not d.get("project"):
                self.sections.move(sid, self.for_animal("", author)["id"])  # прежний проект тоже удалён
            return {"kind": "section", "id": sid}

    def purge(self, item: str) -> dict:
        """Удаляет элемент из корзины безвозвратно."""
        with self._lock:
            row = next((r for r in self.trash() if r["id"] == item), None)
            if row is None:
                raise SectionError("в корзине этого нет", 404)
            target = (self.sections.ws / "state" / "trash" / item).resolve()
            root = (self.sections.ws / "state" / "trash").resolve()
            if not target.is_relative_to(root) or target == root:
                raise SectionError("недопустимый путь в корзине", 400)
            shutil.rmtree(target)
            return {"deleted": 1, "kind": row["kind"], "name": row["name"]}

    def purge_all(self) -> dict:
        """Очищает всю корзину безвозвратно."""
        with self._lock:
            items = self.trash()
            root = (self.sections.ws / "state" / "trash").resolve()
            deleted = 0
            for row in items:
                target = (root / row["id"]).resolve()
                if target.is_relative_to(root) and target != root and target.exists():
                    shutil.rmtree(target)
                    deleted += 1
            return {"deleted": deleted}
