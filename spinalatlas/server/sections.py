"""Срезы: снимок, что о нём известно, и разметка. Всё хранится обычными файлами в images/ и annotations/."""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import threading
import time
import uuid
from functools import wraps
from pathlib import Path
from typing import Literal, Optional

import cv2
import numpy as np
from pydantic import BaseModel, ConfigDict, Field

from ..core import contour, io, neurons, pipeline
from ..tasks.builtin import CONTOUR

SUFFIXES = {".jpg", ".jpeg", ".png", ".tif", ".tiff", ".bmp"}
ID = re.compile(r"^[a-z0-9][a-z0-9-]{0,63}$")
_RU = dict(zip("абвгдеёжзийклмнопрстуфхцчшщъыьэюя", "a b v g d e e zh z i y k l m n o p r s t u f h ts ch sh sch - y - e yu ya".split()))
MAX_THUMBS_BYTES = 1 << 30  # 1 GiB LRU-лимит кэша уменьшенных копий
DELETABLE_ANNOTATIONS = ("gray", "points", "control", "borders")


def _stat_key(p: Path) -> tuple[int, int] | None:
    try:
        st = p.stat()
        return (st.st_mtime_ns, st.st_size)
    except OSError:
        return None


class SectionError(ValueError):
    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = status


class Meta(BaseModel):
    """Неизвестное остаётся пустым: догадки пишутся только в примечание."""
    model_config = ConfigDict(extra="forbid")
    name: str = Field(..., min_length=1, max_length=120, title="Название")
    project: str = Field("", max_length=64, title="Проект")
    animal: str = Field("", max_length=80, title="Животное", description="Если проект не указан, срез попадёт в проект этого животного")
    stain: Literal["", "myelin", "neun", "other"] = Field("", title="Окраска")
    um_per_px: Optional[float] = Field(None, gt=0, title="Масштаб, мкм/пиксель")
    segment: str = Field("", max_length=20, title="Сегмент, если известен")
    quarter_turns: int = Field(0, ge=0, le=3, title="Повороты на 90° против часовой стрелки")
    note: str = Field("", max_length=4000, title="Примечание")


def write_json(p: Path, data) -> None:
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(f"{p.name}.{uuid.uuid4().hex[:8]}.tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, p)


_ABOUT = ("author", "updated_at", "revision", "note")


def content(d: dict | None) -> dict | None:
    """Сама разметка, без сведений о том, кто и когда её сохранил: по ней видно, изменилась ли она."""
    return None if d is None else {k: v for k, v in d.items() if k not in _ABOUT}


def rotate(points: list, quarter: int, width: int, height: int) -> list:
    """Точки снимка width × height после поворота на четверть оборота против часовой стрелки quarter раз."""
    p, w, h = [tuple(q) for q in points], width, height
    for _ in range(quarter % 4):
        p, w, h = [(y, w - 1 - x) for x, y in p], h, w
    return [[float(x), float(y)] for x, y in p]


def slug(name: str) -> str:
    s = "".join(_RU.get(c, c) for c in name.lower())
    return re.sub(r"-+", "-", re.sub(r"[^a-z0-9]+", "-", s)).strip("-")[:40] or "section"


def identity(kind: str, key: str, data: dict) -> str:
    """Прежние описания читаются без перезаписи. При первой записи ключ сохраняется."""
    if uid := data.get("uid"):
        if not isinstance(uid, str) or not re.fullmatch("[a-f0-9]{32}", uid):
            raise SectionError("неверный постоянный идентификатор", 422)
        return uid
    source = [kind, key, data.get("created_at"), data.get("created_by"), data.get("sha256")]
    return uuid.uuid5(uuid.NAMESPACE_URL, "spinalatlas:" + json.dumps(source)).hex


def synchronized(fn):
    @wraps(fn)
    def locked(self, *args, **kwargs):
        with self.lock:
            return fn(self, *args, **kwargs)
    return locked


class Sections:
    def __init__(self, workspace: Path):
        self.lock = threading.RLock()
        self.ws, self.root = workspace, workspace / "images"
        self.thumbs = workspace / "state" / "thumbs"
        self._meta_lock = threading.Lock()
        self._meta_cache: dict[str, dict] = {}
        self._thumb_guard = threading.Lock()
        self._thumb_locks: dict[str, threading.Lock] = {}
        self.max_thumbs_bytes = MAX_THUMBS_BYTES

    def _invalidate(self, sid: str) -> None:
        with self._meta_lock:
            self._meta_cache.pop(sid, None)

    def _thumb_lock(self, key: str) -> threading.Lock:
        with self._thumb_guard:
            if len(self._thumb_locks) > 512:
                idle = [k for k, lk in self._thumb_locks.items() if k != key and not lk.locked()]
                for k in idle[:len(idle) // 2 + 1]:
                    self._thumb_locks.pop(k, None)
            lock = self._thumb_locks.get(key)
            if lock is None:
                lock = threading.Lock()
                self._thumb_locks[key] = lock
            return lock

    def _evict_thumbs(self, keep: Path | None = None) -> None:
        """LRU-очистка кэша миниатюр по общему объёму в байтах."""
        if not self.thumbs.exists():
            return
        with self._thumb_guard:
            files: list[tuple[float, int, Path]] = []
            total = 0
            for root_dir, _, names in os.walk(self.thumbs):
                for name in names:
                    if not name.endswith(".jpg"):
                        continue
                    p = Path(root_dir) / name
                    try:
                        st = p.stat()
                    except OSError:
                        continue
                    total += st.st_size
                    files.append((st.st_mtime, st.st_size, p))
            if total <= self.max_thumbs_bytes:
                return
            target = int(self.max_thumbs_bytes * 0.85)
            files.sort(key=lambda item: item[0])
            for _, size, p in files:
                if total <= target:
                    break
                if keep is not None and p == keep:
                    continue
                try:
                    p.unlink(missing_ok=True)
                    total -= size
                except OSError:
                    continue

    def folder(self, sid: str) -> Path:
        if not ID.match(sid):
            raise SectionError("недопустимое имя среза", 404)
        p = self.root / sid
        if not (p / "section.json").is_file():
            raise SectionError("нет такого среза", 404)
        return p

    def _section_json(self, sid: str) -> dict:
        p = self.folder(sid) / "section.json"
        sec_key = _stat_key(p)
        with self._meta_lock:
            entry = self._meta_cache.get(sid)
            if entry and entry.get("sec_key") == sec_key:
                return entry["sec"]
        sec = json.loads(p.read_text(encoding="utf-8"))
        with self._meta_lock:
            entry = self._meta_cache.setdefault(sid, {})
            entry["sec_key"] = sec_key
            entry["sec"] = sec
        return sec

    def get(self, sid: str) -> dict:
        d = self._section_json(sid)
        a = self.ws / "annotations" / sid
        pts_path, end_path = a / "points.json", a / "conclusion.json"
        pts_key, end_key = _stat_key(pts_path), _stat_key(end_path)
        with self._meta_lock:
            entry = self._meta_cache.get(sid) or {}
            pts_hit = entry.get("pts_key") == pts_key and "pts_flags" in entry
            end_hit = entry.get("end_key") == end_key and "end" in entry
            pts_flags = entry.get("pts_flags") if pts_hit else None
            end = entry.get("end") if end_hit else None
        if not pts_hit:
            points = json.loads(pts_path.read_text(encoding="utf-8")) if pts_key is not None else None
            pts_flags = (bool(points and not points.get("areas")), bool(points and points.get("areas")))
        if not end_hit:
            end = (json.loads(end_path.read_text(encoding="utf-8")) if end_key is not None else None) or {}
        if not pts_hit or not end_hit:
            with self._meta_lock:
                entry = self._meta_cache.setdefault(sid, {})
                entry["pts_key"] = pts_key
                entry["pts_flags"] = pts_flags
                entry["end_key"] = end_key
                entry["end"] = end
        has_points, has_pts_areas = pts_flags
        return {"project": "", **d, "uid": identity("section", sid, d), "id": sid, "image": f"images/{sid}/{d['file']}", "has_gray": (a / "gray.json").is_file(),
                "has_points": has_points, "has_control": (a / "control.json").is_file() or has_pts_areas,
                "conclusion": dict(end) if end.get("job") else None, "conclusion_revision": end.get("revision", 0)}

    def _sids(self) -> list[str]:
        if not self.root.is_dir():
            return []
        out = []
        with os.scandir(self.root) as it:
            for e in it:
                if e.is_dir() and ID.match(e.name) and os.path.isfile(os.path.join(e.path, "section.json")):
                    out.append(e.name)
        return out

    def all(self) -> list[dict]:
        found = [self.get(sid) for sid in self._sids()]
        return sorted(found, key=lambda d: d["created_at"], reverse=True)

    def by_project(self, pid: str) -> list[dict]:
        """Срезы одного проекта без чтения аннотаций и points.json чужих проектов."""
        matched: list[str] = []
        for sid in self._sids():
            if self._section_json(sid).get("project", "") == pid:
                matched.append(sid)
        found = [self.get(sid) for sid in matched]
        return sorted(found, key=lambda d: d["created_at"], reverse=True)

    @synchronized
    def add(self, upload: Path, filename: str, meta: Meta, author: str, move: bool = True, *, uid: str | None = None, resolve_project=None, allow_duplicate_sha: bool = False) -> dict:
        suffix = Path(filename).suffix.lower()
        if suffix not in SUFFIXES:
            raise SectionError(f"формат {suffix or 'без расширения'} не поддерживается: нужен JPEG, PNG, TIFF или BMP")
        try:
            img = io.imread(upload)
        except (ValueError, cv2.error) as e:
            raise SectionError("файл не читается как изображение") from e
        h = hashlib.sha256()
        with open(upload, "rb") as f:
            while block := f.read(1 << 20):
                h.update(block)
        if not allow_duplicate_sha:
            same = next((s for s in self.all() if s["sha256"] == h.hexdigest()), None)
            if same:
                raise SectionError(f"этот снимок уже загружен: «{same['name']}»", 409)
        read = io.tiff_scale(upload) if suffix in (".tif", ".tiff") and meta.um_per_px is None else None
        if read:
            meta = meta.model_copy(update={"um_per_px": round(read, 6)})
        uid = identity("section", "", {"uid": uid or uuid.uuid4().hex})
        reserved = set()
        for f in (self.ws / "state" / "trash").glob("*/image/section.json"):
            key = f.parents[1].name.partition("-")[2]
            reserved.add(key)
            if identity("section", key, json.loads(f.read_text(encoding="utf-8"))) == uid:
                raise SectionError("срез в корзине: сначала восстановите его", 409)
        for f in (self.ws / "state" / "trash").glob("*-project-*/sections/*/image/section.json"):
            key = f.parents[1].name
            reserved.add(key)
            if identity("section", key, json.loads(f.read_text(encoding="utf-8"))) == uid:
                raise SectionError("срез в корзине вместе с проектом: восстановите проект или очистите корзину", 409)
        if any(s["uid"] == uid for s in self.all()):
            raise SectionError("этот срез уже есть", 409)
        if resolve_project is not None:
            meta = resolve_project(meta)
        base = slug(meta.name)
        sid, n = base, 2
        while sid in reserved or (self.root / sid).exists() or (self.ws / "annotations" / sid).exists():
            sid, n = f"{base}-{n}", n + 1
        folder = self.root / sid
        folder.mkdir(parents=True)
        name = "original" + suffix
        (shutil.move if move else shutil.copyfile)(str(upload), str(folder / name))
        write_json(folder / "section.json", {**meta.model_dump(), "uid": uid, "file": name, "original_name": Path(filename).name[:200], "width": img.shape[1], "height": img.shape[0],
                                             "sha256": h.hexdigest(), **({"scale_from": "файл"} if read else {}), "created_by": author, "created_at": time.time()})
        self._invalidate(sid)
        return self.get(sid)

    @synchronized
    def update(self, sid: str, meta: Meta, author: str = "") -> dict:
        p = self.folder(sid) / "section.json"
        old = json.loads(p.read_text(encoding="utf-8"))
        old["uid"] = identity("section", sid, old)
        g = self.annotation(sid, "gray")
        if g and (turn := (meta.quarter_turns - g["quarter_turns"]) % 4):  # контур поворачивается вместе со снимком
            size = (old["width"], old["height"]) if g["quarter_turns"] % 2 == 0 else (old["height"], old["width"])
            new = {**content(g), "xy": rotate(g["xy"], turn, *size), "quarter_turns": meta.quarter_turns, "note": "повёрнут вместе со снимком"}
            if g.get("canal"):
                new["canal"] = rotate([g["canal"]], turn, *size)[0]
            if g.get("cord"):
                new["cord"] = rotate(g["cord"], turn, *size)
            self.save_annotation(sid, "gray", new, author or g.get("author", ""), g.get("revision", 0))
        if meta.um_per_px != old.get("um_per_px"):
            old.pop("scale_from", None)
        write_json(p, {**old, **meta.model_dump(), "project": meta.project or old.get("project", "")})
        self._invalidate(sid)
        return self.get(sid)

    @synchronized
    def move(self, sid: str, project: str) -> None:
        p = self.folder(sid) / "section.json"
        write_json(p, {**json.loads(p.read_text(encoding="utf-8")), "project": project})
        self._invalidate(sid)

    @synchronized
    def delete(self, sid: str) -> None:
        """Срез уходит в корзину рабочего пространства, а не удаляется безвозвратно."""
        folder = self.folder(sid)
        trash_root = self.ws / "state" / "trash"
        base_name = f"{int(time.time())}-{sid}"
        trash = trash_root / base_name
        suffix = 2
        while trash.exists():
            trash = trash_root / f"{base_name}-{suffix}"
            suffix += 1
        trash.mkdir(parents=True)
        os.replace(folder, trash / "image")
        try:
            if (self.ws / "annotations" / sid).exists():
                os.replace(self.ws / "annotations" / sid, trash / "annotations")
        except OSError:
            os.replace(trash / "image", folder)
            trash.rmdir()
            raise
        self._invalidate(sid)
        shutil.rmtree(self.thumbs / sid, ignore_errors=True)

    @synchronized
    def trashed_conclusion(self, job_id: str) -> bool:
        trash_root = self.ws / "state" / "trash"
        for pattern in ("*/annotations/conclusion.json", "*/sections/*/annotations/conclusion.json"):
            for p in trash_root.glob(pattern):
                try:
                    if json.loads(p.read_text(encoding="utf-8")).get("job") == job_id:
                        return True
                except (OSError, ValueError):
                    continue
        return False

    def view(self, sid: str, width: int, turns: int = 0) -> Path:
        """Уменьшенная копия снимка. Считается один раз (single-flight) и хранится в LRU-кэше."""
        d = self.get(sid)
        width = min(max(32, width), d["width"] if turns % 2 == 0 else d["height"])
        out = self.thumbs / sid / f"{d['sha256'][:12]}-{width}-{turns % 4}.jpg"
        if out.exists():
            try:
                if time.time() - out.stat().st_mtime > 60:
                    os.utime(out, None)
            except OSError:
                pass
            return out
        with self._thumb_lock(str(out)):
            if not out.exists():
                img = np.rot90(io.imread(self.ws / d["image"]), turns % 4)
                if width < img.shape[1]:
                    img = cv2.resize(img, (width, max(1, round(img.shape[0] * width / img.shape[1]))), interpolation=cv2.INTER_AREA)
                out.parent.mkdir(parents=True, exist_ok=True)
                tmp = out.with_name(f"{uuid.uuid4().hex}.jpg")
                io.imwrite(tmp, np.ascontiguousarray(img))
                os.replace(tmp, out)
                self._evict_thumbs(keep=out)
        return out

    def contour(self, sid: str, cells_job: str | None) -> dict:
        """Контуры, найденные программой на повёрнутом снимке."""
        d = self.get(sid)
        img = pipeline.turned(io.imread(self.ws / d["image"]), d["quarter_turns"])
        if d["stain"] != "neun":
            return {**contour.myelin(img, CONTOUR), "quarter_turns": d["quarter_turns"]}
        p = self.annotation(sid, "points")
        if p and not p.get("areas") and sum(q["sure"] for q in p["points"]) >= 20:
            xy = [[q["x"], q["y"]] for q in p["points"] if q["sure"]]
        elif cells_job:
            xy = neurons.centers(np.load(self.ws / "runs" / cells_job / "cells.npz")["labels"].astype(np.int32))[0].tolist()
        else:
            raise SectionError("контур на NeuN находится по нейронам: сначала запустите поиск нейронов или обведите контур сами", 409)
        return {**contour.neun(np.array(rotate(xy, d["quarter_turns"], d["width"], d["height"])), img.shape[:2]), "quarter_turns": d["quarter_turns"]}

    # --- разметка ---
    def _read(self, sid: str, kind: str) -> dict | None:
        p = self.ws / "annotations" / sid / f"{kind}.json"
        return json.loads(p.read_text(encoding="utf-8")) if p.is_file() else None

    def annotation(self, sid: str, kind: str) -> dict | None:
        """gray — контуры, points — нейроны всего снимка, control — участки, размеченные целиком для оценки программы,
        borders — границы на срезе, conclusion — принятый результат."""
        self.folder(sid)
        d = self._read(sid, kind)
        if d is None and kind == "control" and (old := self._read(sid, "points") or {}).get("areas"):
            return {**old, "revision": 0}  # прежние сборки хранили участки вместе с точками
        return d

    @synchronized
    def save_annotation(self, sid: str, kind: str, data: dict, author: str, base: int | None) -> dict:
        old = self.annotation(sid, kind)
        if ((old or {}).get("revision") or 0) != (base or 0):
            raise SectionError("разметку за это время изменил другой человек: откройте её заново", 409)
        if old:
            self.freeze(sid, kind)  # разметка, сделанная до появления истории
        new = {**data, "author": author, "updated_at": time.time(), "revision": (base or 0) + 1}
        write_json(self.ws / "annotations" / sid / f"{kind}.json", new)
        self.freeze(sid, kind)
        self._invalidate(sid)
        return new

    @synchronized
    def delete_annotation(self, sid: str, kind: str, author: str = "") -> None:
        """Сбрасывает ручную разметку (возврат к автоопределению), сохраняя текущую версию в history/."""
        if kind not in DELETABLE_ANNOTATIONS:
            raise SectionError("этот вид разметки нельзя сбросить", 422)
        self.folder(sid)
        p = self.ws / "annotations" / sid / f"{kind}.json"
        if p.is_file():
            self.freeze(sid, kind)
            p.unlink(missing_ok=True)
            self._invalidate(sid)

    @synchronized
    def freeze(self, sid: str, kind: str) -> str | None:
        """Неизменяемая копия нынешней разметки в history. Возвращает путь внутри рабочего пространства."""
        d = self.annotation(sid, kind)
        if d is None:
            return None
        text = json.dumps(d, ensure_ascii=False, indent=1)
        name = f"{kind}-{d.get('revision') or 0:04d}-{hashlib.sha256(text.encode()).hexdigest()[:8]}.json"
        p = self.ws / "annotations" / sid / "history" / name
        if not p.is_file():
            write_json(p, d)
        return p.relative_to(self.ws).as_posix()

    @synchronized
    def inputs(self, s: dict) -> dict:
        """Снимок и разметка среза для расчёта, замороженные на этот момент: пока расчёт ждёт очереди, их могут исправить."""
        g = self.annotation(s["id"], "gray")
        if g and g["quarter_turns"] != s["quarter_turns"]:
            raise SectionError("контур серого вещества обведён при другом повороте снимка: обведите его заново или верните прежний поворот", 409)
        return {"name": s["name"], "image": s["image"], "um_per_px": s["um_per_px"], "quarter_turns": s["quarter_turns"], "gray": self.freeze(s["id"], "gray")}

    def marked(self, sid: str) -> str:
        """Нейроны, отмеченные человеком на всём снимке."""
        p = self.annotation(sid, "points")
        if not p or not any(q["sure"] for q in p["points"]):
            raise SectionError("на срезе нет уверенных точек: сначала разметьте нейроны", 422)
        if p.get("areas"):
            raise SectionError("размечены только отдельные участки, а не весь снимок: по ним можно оценить программу, но не посчитать нейроны среза", 422)
        return self.freeze(sid, "points")

    @staticmethod
    def title(s: dict, kind: str) -> str:
        return f"{s['name']}: " + {"section.myelin": "карта пластин", "section.neurons": "нейроны по пластинам", "section.borders": "карта с правкой границ", "cells.segment": "поиск нейронов"}[kind]

    def versions(self, sid: str, kind: str) -> list[dict]:
        """История разметки, новые версии первыми."""
        self.folder(sid)
        found = [json.loads(p.read_text(encoding="utf-8")) for p in sorted((self.ws / "annotations" / sid / "history").glob(f"{kind}-*.json"))]
        return sorted(found, key=lambda d: d.get("revision") or 0, reverse=True)
