"""Успехи одного ученика: небольшой файл, который переживает обновления и сбои записи."""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import threading
import time
import uuid
from pathlib import Path

_lock = threading.RLock()


class Progress:
    def __init__(self, root: Path, learner: str):
        self.root = Path(root)
        self.path = self.root / f"progress-{hashlib.sha256(learner.lower().encode()).hexdigest()[:16]}.json"
        self.learner = learner

    def load(self) -> dict:
        with _lock:
            for p in (self.path, self.path.with_suffix(".bak")):
                try:
                    d = json.loads(p.read_text(encoding="utf-8"))
                    if d.get("schema") == 1:
                        return d
                except FileNotFoundError:
                    continue
                except (OSError, ValueError):  # файл повреждён: берём предыдущую копию
                    continue
            return {"schema": 1, "learner": self.learner, "track": "main", "units": {}}

    def change(self, f) -> dict:
        """Изменение целиком: прочитать, исправить, записать. Прошлая версия остаётся рядом."""
        with _lock:
            d = self.load()
            f(d)
            self.root.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_name(f"{self.path.name}.{uuid.uuid4().hex[:8]}.tmp")
            with open(tmp, "w", encoding="utf-8") as out:
                json.dump(d, out, ensure_ascii=False, indent=1)
                out.flush()
                os.fsync(out.fileno())
            if self.path.exists():
                shutil.copyfile(self.path, self.path.with_suffix(".bak"))
            os.replace(tmp, self.path)
            return d

    @staticmethod
    def _unit_from(d: dict, unit: dict) -> dict:
        u = d["units"].get(unit["id"], {})
        return u if u.get("version") == unit["version"] else {"version": unit["version"], "answers": {}, "hints": 0, "before": u.get("quiz_at") and u}

    def unit(self, unit: dict) -> dict:
        """Запись урока. Если урок обновился, прежний зачёт остаётся в истории, но сдаётся заново."""
        return self._unit_from(self.load(), unit)

    def update(self, unit: dict, **values) -> dict:
        saved: dict = {}

        def edit(d: dict) -> None:
            now = {**self._unit_from(d, unit), **values}
            d["units"][unit["id"]] = now
            saved.clear()
            saved.update(now)

        self.change(edit)
        return saved

    def answer(self, unit: dict, answers: dict[str, str]) -> dict:
        """Проверяет ответы. Верные запоминаются, поэтому исправлять нужно только ошибки."""
        result: dict = {}

        def edit(d: dict) -> None:
            old = self._unit_from(d, unit)
            kept = dict(old.get("answers", {}))
            notes = {}
            for q in unit["quiz"]:
                o = next((o for o in q["options"] if o["id"] == answers.get(q["id"])), None)
                if o is None:
                    continue
                notes[q["id"]] = {"right": bool(o.get("right")), "why": o["why"]}
                if o.get("right"):
                    kept[q["id"]] = o["id"]
            passed = len(kept) == len(unit["quiz"])
            d["units"][unit["id"]] = {**old, "answers": kept, "quiz_at": old.get("quiz_at") or (time.time() if passed else None)}
            result["notes"], result["passed"] = notes, passed

        self.change(edit)
        return result


def complete(unit: dict, u: dict) -> bool:
    return (bool(u.get("quiz_at")) or not unit["quiz"]) and (unit["kind"] == "quiz" or bool(u.get("task_at")))
