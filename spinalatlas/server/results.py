"""Результаты расчётов: из чего получены, не изменились ли с тех пор входы, совпал ли повтор."""
from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path

from ..core import compare, io
from ..core.paths import use_workspace
from ..core.regions import current_edits
from ..orchestrator.store import QueueError
from ..tasks.inputs import ATLAS, FILE, IMAGE
from .sections import Sections, content


@lru_cache(256)
def _frozen(run: Path, stamp: float) -> tuple[dict, dict, dict]:
    """Описание входов, разметка из копий и правки атласа для позиций, из которых построена карта. Готовый результат не меняется."""
    d = json.loads((run / FILE).read_text(encoding="utf-8"))
    copies = {k: json.loads((run / f["copy"]).read_text(encoding="utf-8")) for k, f in d["files"].items() if f.get("copy", "").endswith(".json")}
    edits = copies.pop(ATLAS, {})
    try:
        used = list(json.loads((run / "result.json").read_text(encoding="utf-8"))["candidates"])
    except (OSError, ValueError, KeyError):
        used = []
    return d, copies, {i: edits.get(i) for i in used}


class Results:
    def __init__(self, workspace: Path, sections: Sections):
        self.ws, self.sections = Path(workspace), sections

    def folder(self, job_id: str) -> Path:
        return self.ws / "runs" / job_id

    def frozen(self, job_id: str) -> tuple[dict, dict, dict] | None:
        """None — расчёт сделан сборкой, которая входы ещё не записывала."""
        p = self.folder(job_id) / FILE
        return _frozen(p.parent, p.stat().st_mtime) if p.is_file() else None

    def edits(self) -> dict:
        with use_workspace(self.ws):
            return current_edits()

    def stale(self, job_id: str, section: dict, edits: dict | None = None) -> list[dict] | None:
        """Что изменилось после расчёта. Пустой список — результат свежий, None — входы не записаны."""
        got = self.frozen(job_id)
        if got is None:
            return None
        d, copies, atlas = got
        p, out = d["params"], []
        for k in ("quarter_turns", "um_per_px"):
            if k in p and p[k] != section[k]:
                out.append({"what": k, "was": p[k], "now": section[k]})
        for kind in ("gray", "points"):
            if kind not in p or (kind == "points" and not p[kind]):
                continue
            now = self.sections.annotation(section["id"], kind)
            if content(copies.get(kind)) != content(now):
                out.append({"what": kind, "was": (copies.get(kind) or {}).get("revision"), "now": (now or {}).get("revision")})
        if atlas:
            edits = self.edits() if edits is None else edits
            if moved := [i for i, was in atlas.items() if edits.get(i) != was]:
                out.append({"what": ATLAS, "positions": moved})
        return out

    def repeat(self, job: dict) -> dict:
        """Задача с теми же входами. Файлы берутся из копий рядом с результатом, поэтому новые правки её не касаются."""
        got = self.frozen(job["id"])
        if job["state"] != "done" or got is None:
            raise QueueError("у этого расчёта не записаны входы: он сделан прежней сборкой, точно повторить его нельзя" if job["state"] == "done" else "повторить с теми же входами можно только готовый расчёт", 409)
        d, params = got[0], dict(got[0]["params"])
        for name, f in d["files"].items():
            if "copy" in f:
                params[name] = f"runs/{job['id']}/{f['copy']}"
            elif name == IMAGE and (not (self.ws / f["path"]).is_file() or io.sha256(self.ws / f["path"]) != f["sha256"]):
                raise QueueError("снимок с тех пор удалён или заменён: повторить расчёт нельзя", 409)
        return {"type": job["type"], "title": f"{job['title']}, повтор"[:200], "params": params, "section": job["section"], "depends_on": [job["id"]],
                "extra": {"repeat_of": job["id"]}}

    def compare(self, a: str, b: str) -> dict:
        for i in (a, b):
            if not (self.folder(i) / "result.json").is_file() and not (self.folder(i) / FILE).is_file():
                raise QueueError("у расчёта нет результата", 404)
        return compare.compare(self.folder(a), self.folder(b))
