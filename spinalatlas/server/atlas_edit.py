"""Правка атласа через интерфейс. Координаты для экрана — пиксели страницы (x, y), в файлах — миллиметры."""
from __future__ import annotations

import hashlib
import json
import os
import threading
import time
import uuid
from functools import lru_cache
from pathlib import Path

import numpy as np

from ..core import atlas, lamina, regions, report
from ..core.paths import RESOURCES, use_workspace

REVIEWED, DRAFT = "проверено человеком", "черновик, правка не закончена"


class EditError(ValueError):
    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = status


@lru_cache(1)
def positions() -> dict:
    return atlas.load()


@lru_cache(4)
def _cost(pid: str):
    return lamina.cost_map(lamina.page_image(positions()[pid]))


@lru_cache(128)
def _plate_size(pid: str) -> tuple[int, int]:
    h, w = lamina.page_image(positions()[pid]).shape[:2]
    return int(w), int(h)


@lru_cache(1)
def _builtin_status() -> dict[str, str]:
    return {i: json.loads((RESOURCES / "atlas" / "edits" / f"{i}.json").read_text(encoding="utf-8"))["status"] for i in positions()}


@lru_cache(1)
def doubts() -> dict[str, str]:
    """Сомнения, записанные при оцифровке: с них стоит начинать проверку."""
    return json.loads((RESOURCES / "atlas" / "doubts.json").read_text(encoding="utf-8"))["doubts"]


_PREVIEWS: dict[tuple, str] = {}


class AtlasEdits:
    def __init__(self, workspace: Path):
        self.ws, self._lock = workspace, threading.Lock()

    def _pos(self, pid: str) -> dict:
        if pid not in positions():
            raise EditError("нет такой позиции атласа", 404)
        return positions()[pid]

    @staticmethod
    def _to_px(xy, pos) -> list:
        return lamina.to_px(xy, pos)[:, ::-1].tolist() if len(xy) else []

    @staticmethod
    def _to_mm(points, pos) -> np.ndarray:
        p = np.asarray(points, float)
        if p.ndim != 2 or p.shape[1] != 2 or not np.isfinite(p).all():
            raise EditError("линия должна быть списком точек [x, y]", 422)
        return lamina.to_mm(p[:, ::-1], pos)

    def preview(self, pid: str) -> str:
        """Маленькая картинка позиции: край среза и пластины, как они обведены сейчас."""
        pos, own = self._pos(pid), self.ws / "atlas_edits" / f"{pid}.json"
        key = (str(self.ws), pid, own.stat().st_mtime_ns if own.exists() else 0)
        if key not in _PREVIEWS:
            path = lambda g: "".join("M" + "L".join(f"{x:.0f},{y:.0f}" for x, y in self._to_px(np.array(r.coords)[:-1], pos)) + "Z" for q in getattr(g, "geoms", [g]) for r in (q.exterior, *q.interiors))
            with use_workspace(self.ws):
                regs = sorted(regions.load(pid), key=lambda r: -r["polygon"].area)
            edge, slack = pos.get("cord") or pos["gray_matter"], 1.2 * pos["mm_per_px"]
            box = np.array(self._to_px(np.array(edge.envelope.exterior.coords), pos))
            x, y, w, h = *box.min(0), *np.ptp(box, 0)
            body = "".join(f'<path d="{path(r["polygon"].simplify(slack))}" fill="{report.COLORS.get(r["name"], "#888888")}" stroke="#26343a" stroke-width="{w / 420:.1f}"/>' for r in regs)
            if len(_PREVIEWS) > 400:
                _PREVIEWS.clear()
            _PREVIEWS[key] = (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="{x - w * .03:.0f} {y - h * .03:.0f} {w * 2.06:.0f} {h * 1.06:.0f}"><g id="h">'
                              f'<path d="{path(edge.simplify(slack))}" fill="#e6e9ea" stroke="#7b8a90" stroke-width="{w / 200:.1f}"/>{body}</g>'
                              f'<use href="#h" transform="matrix(-1 0 0 1 {2 * (x + w):.0f} 0)"/></svg>')  # в атласе нарисована одна половина среза
        return _PREVIEWS[key]

    def list(self) -> list[dict]:
        out = []
        for pid, p in positions().items():
            own = self.ws / "atlas_edits" / f"{pid}.json"
            e = json.loads(own.read_text(encoding="utf-8")) if own.exists() else {}
            status = e.get("status") or _builtin_status()[pid]
            out.append({"id": pid, "segment": p["segment"], "part": p["part"], "gray_mm2": p["gray_mm2"], "edited": own.exists(), "status": status,
                        "reviewed": status == REVIEWED, "author": e.get("author"), "updated_at": e.get("updated_at"), "revision": e.get("revision", 0), "doubt": doubts().get(pid)})
        return out

    def _regions(self, regs, pos) -> list[dict]:
        return [{"name": r["name"], "color": report.COLORS.get(r["name"], "#888888"), "title": report.FULL.get(r["name"], ""),
                 "polygon": self._to_px(np.array(r["polygon"].exterior.coords), pos)} for r in sorted(regs, key=lambda r: -r["polygon"].area)]

    def get(self, pid: str) -> dict:
        pos = self._pos(pid)
        pw, ph = _plate_size(pid)
        with use_workspace(self.ws):
            e, regs = lamina.load_edit(pid), regions.load(pid)
        return {"id": pid, "segment": pos["segment"], "part": pos["part"], "mm_per_px": pos["mm_per_px"], "mid_px": pos["mid_px"], "zero_px": pos["zero_px"],
                "plate_width": pw, "plate_height": ph,
                "outline": self._to_px(np.array(pos["gray_matter"].exterior.coords), pos), "lines": [self._to_px(q, pos) for q in e["lines"]],
                "virtual": [self._to_px(q, pos) for q in e["virtual"]], "labels": [[n, *self._to_px([xy], pos)[0]] for n, xy in e["labels"]],
                "regions": self._regions(regs, pos), "status": e["status"], "reviewed": e["status"] == REVIEWED, "author": e.get("author"),
                "updated_at": e.get("updated_at"), "revision": e.get("revision", 0), "edited": (self.ws / "atlas_edits" / f"{pid}.json").exists(), "doubt": doubts().get(pid),
                "names": [{"name": n, "color": report.COLORS.get(n, "#888888"), "title": report.FULL.get(n, "")} for n in regions.ORDER]}

    def snap(self, pid: str, points: list, closed: bool) -> list:
        self._pos(pid)
        p = np.asarray(points, float)
        if p.ndim != 2 or p.shape[1] != 2 or not 2 <= len(p) <= 500 or not np.isfinite(p).all():
            raise EditError("для притягивания нужно от 2 до 500 точек", 422)
        cost = _cost(pid)
        if (p < 0).any() or (p[:, 0] >= cost.shape[1]).any() or (p[:, 1] >= cost.shape[0]).any():
            raise EditError("точка вне страницы атласа", 422)
        if np.abs(np.diff(p, axis=0)).max() > 400:
            raise EditError("точки слишком далеко друг от друга: ставьте их через 50–100 пикселей", 422)
        return lamina.snap(p[:, ::-1], cost, closed)[:, ::-1].tolist()

    def _read(self, body: dict, pos: dict) -> tuple[list, list, list]:
        lines, virtual = ([self._to_mm(q, pos) for q in body[k] if len(q) > 1] for k in ("lines", "virtual"))
        labels = []
        for n, x, y in body["labels"]:
            if n not in regions.ORDER:
                raise EditError(f"неизвестное имя области: {n}", 422)
            labels.append((n, tuple(self._to_mm([[x, y]], pos)[0])))
        return lines, virtual, labels

    def check(self, pid: str, body: dict) -> dict:
        pos = self._pos(pid)
        lines, virtual, labels = self._read(body, pos)
        r6 = lambda k: [np.round(q, lamina.DIGITS) for q in k]
        regs, problems = lamina.regions(pos["gray_matter"], [*r6(lines), *r6(virtual)], labels)
        return {"regions": self._regions(regs, pos), "problems": problems}

    def save(self, pid: str, body: dict, reviewed: bool, revision: int, author: str) -> dict:
        pos = self._pos(pid)
        with self._lock, use_workspace(self.ws):
            old = lamina.load_edit(pid)
            if old.get("revision", 0) != revision:
                raise EditError(f"позицию за это время изменил {old.get('author') or 'другой человек'}: откройте её заново", 409)
            lines, virtual, labels = self._read(body, pos)
            _, problems = lamina.regions(pos["gray_matter"], [*lines, *virtual], labels)
            if reviewed and problems:
                raise EditError("нельзя отметить проверенной, пока есть замечания: " + "; ".join(problems), 422)
            self._keep(pid)
            lamina.save(pid, pos, lines, labels, REVIEWED if reviewed else DRAFT, virtual, {"author": author, "updated_at": time.time(), "revision": self._next_revision(pid, revision)})
        return {**self.get(pid), "problems": problems}

    def adopt(self, pid: str, e: dict, choose=None) -> str:
        """Для двух разных пользовательских правок требуем явного решения о версии."""
        pos = self._pos(pid)
        with self._lock, use_workspace(self.ws):
            old = lamina.load_edit(pid)
            own = (self.ws / "atlas_edits" / f"{pid}.json").exists()
            try:
                shape = lambda d: ([np.asarray(q, float).reshape(-1, 2).tolist() for q in d["lines"]], [np.asarray(q, float).reshape(-1, 2).tolist() for q in d["virtual"]], [[n, [float(v) for v in xy]] for n, xy in d["labels"]])
                lines, virtual, labels = shape(e)
            except (KeyError, TypeError, ValueError) as x:
                raise EditError(f"правка позиции {pid} в архиве испорчена", 422) from x
            if any(n not in regions.ORDER for n, _ in labels) or not all(np.isfinite(q).all() for q in map(np.asarray, lines + virtual)):
                raise EditError(f"правка позиции {pid} в архиве испорчена", 422)
            reviewed = e.get("status") == REVIEWED
            if shape(old) == (lines, virtual, labels) and (old.get("status") == REVIEWED) == reviewed:
                return "same"
            if own and choose is None:
                raise EditError(f"выберите версию правки позиции {pid}", 409)
            if own and not choose(pid, old, e):
                return "older"
            _, problems = lamina.regions(pos["gray_matter"], [np.asarray(q) for q in (*lines, *virtual)], [(n, tuple(xy)) for n, xy in labels])
            self._keep(pid)
            lamina.save(pid, pos, [np.asarray(q) for q in lines], [(n, tuple(xy)) for n, xy in labels], REVIEWED if reviewed and not problems else DRAFT, [np.asarray(q) for q in virtual],
                        {"author": str(e.get("author") or "из архива"), "updated_at": e.get("updated_at") or time.time(), "revision": self._next_revision(pid, old.get("revision", 0))})
        return "taken"

    def snapshot(self) -> str:
        """Нынешние правки одним неизменяемым файлом: расчёт возьмёт их, даже если пока он ждёт, атлас изменят."""
        with self._lock, use_workspace(self.ws):
            text = json.dumps(regions.current_edits(), ensure_ascii=False, sort_keys=True)
        p = self.ws / "atlas_edits" / "snapshots" / f"{hashlib.sha256(text.encode()).hexdigest()[:16]}.json"
        if not p.is_file():
            p.parent.mkdir(parents=True, exist_ok=True)
            tmp = p.with_suffix(f".{uuid.uuid4().hex[:8]}.tmp")
            tmp.write_text(text, encoding="utf-8")
            os.replace(tmp, p)
        return p.relative_to(self.ws).as_posix()

    def _next_revision(self, pid: str, current: int) -> int:
        """Монотонный номер ревизии с учётом history/: возврат к встроенной обводке не перезаписывает прежние правки."""
        best = current
        h = self.ws / "atlas_edits" / "history"
        if h.is_dir():
            prefix = f"{pid}-"
            for q in h.glob(f"{pid}-*.json"):
                tail = q.stem.removeprefix(prefix).split("-", 1)[0]
                if tail.isdigit():
                    best = max(best, int(tail))
        return best + 1

    def _keep(self, pid: str) -> None:
        p = self.ws / "atlas_edits" / f"{pid}.json"
        if p.exists():
            h = self.ws / "atlas_edits" / "history"
            h.mkdir(exist_ok=True)
            e = json.loads(p.read_text(encoding="utf-8"))
            dst = h / f"{pid}-{e.get('revision', 0):04d}.json"
            if dst.exists():
                dst = h / f"{pid}-{e.get('revision', 0):04d}-{uuid.uuid4().hex[:6]}.json"
            dst.write_bytes(p.read_bytes())

    def revert(self, pid: str) -> dict:
        """Возвращает встроенную обводку. Своя правка остаётся в истории."""
        self._pos(pid)
        with self._lock:
            self._keep(pid)
            for p in (self.ws / "atlas_edits" / f"{pid}.json", self.ws / "atlas_edits" / "regions" / f"{pid}.geojson"):
                if p.exists():
                    os.unlink(p)
        return self.get(pid)

    def plate(self, pid: str) -> Path:
        self._pos(pid)
        return RESOURCES / "atlas" / "plates" / f"{pid}.jpg"
