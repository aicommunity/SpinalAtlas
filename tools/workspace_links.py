"""Проверка прежнего рабочего пространства. Без --apply не меняет описания.

python -m tools.workspace_links WORKSPACE
python -m tools.workspace_links RECOVERED_COPY --apply

Запускать без работающего сервера. На первом проходе --apply нужна проверенная
копия workspace_snapshot.py. Изменяет только описания проектов и срезов.
Старые результаты без подтверждённых входов остаются в истории.
"""
from __future__ import annotations

import argparse
import json
import sqlite3
from collections import Counter
from contextlib import closing
from pathlib import Path

from spinalatlas.server.sections import identity, write_json

from .workspace_snapshot import DATABASE, digest, verify


def read(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def audit(root: Path, apply: bool = False) -> dict:
    root = root.resolve()
    if not (root / "images").is_dir():
        raise ValueError("нет каталога снимков")
    rows, updates = [], []
    projects = {p.parent.name: p for p in (root / "projects").glob("*/project.json")}
    images = {p.parent.name: p for p in (root / "images").glob("*/section.json")}
    records = []
    for kind, files in (("project", projects), ("section", images)):
        for key, path in files.items():
            data = read(path)
            uid = identity(kind, key, data)
            records.append((kind, key, path, data, uid))
    by_uid = Counter(q[4] for q in records)
    ambiguous = {p.parents[1].name.partition("-")[2] for p in (root / "state/trash").glob("*/image/section.json")}
    ambiguous_projects = {p.parent.name.partition("-project-")[2] for p in (root / "state/trash").glob("*/project.json")}
    good = {}
    for kind, key, path, data, uid in records:
        status = "confirmed"
        if by_uid[uid] != 1 or key in (ambiguous if kind == "section" else ambiguous_projects):
            status = "ambiguous"
        elif kind == "section":
            image = path.parent / data["file"]
            if data.get("project") not in projects:
                status = "missing_project"
            elif data["project"] in ambiguous_projects:
                status = "ambiguous"
            elif not image.is_file() or digest(image) != data.get("sha256"):
                status = "image_mismatch"
            else:
                good[key] = (uid, data["sha256"])
        if status == "confirmed" and not data.get("uid"):
            updates.append((path, data, uid))
        rows.append({"kind": kind, "id": key, "status": status, "uid": uid})
    jobs = {}
    if (root / DATABASE).is_file():
        with closing(sqlite3.connect((root / DATABASE).as_uri() + "?mode=ro", uri=True)) as db:
            jobs = dict(db.execute("SELECT id,section FROM jobs WHERE section IS NOT NULL AND state='done'"))
    for job, sid in jobs.items():
        path = root / "runs" / job
        status = "missing_result"
        if path.is_dir():
            status = "missing_inputs"
            if (path / "inputs.json").is_file():
                d = read(path / "inputs.json")
                sample = d.get("params", {}).get("specimen") or {}
                sha = d.get("files", {}).get("image", {}).get("sha256")
                status = "ambiguous"
                if sid in good and sha == good[sid][1]:
                    if not sample:
                        status = "legacy_image_only"
                    elif (sample.get("uid"), sample.get("sha256")) == good[sid]:
                        status = "confirmed"
        rows.append({"kind": "job", "id": job, "section": sid, "status": status})
    for path in (root / "annotations").glob("*/conclusion.json"):
        job = read(path).get("job")
        if job and jobs.get(job) != path.parent.name:
            rows.append({"kind": "conclusion", "id": path.parent.name, "job": job, "status": "missing_link"})
    for pid in projects:
        path = projects[pid].with_name("series.json")
        if path.is_file():
            for sid in read(path)["order"]:
                if sid not in good or read(images[sid]).get("project") != pid:
                    rows.append({"kind": "series", "id": pid, "section": sid, "status": "missing_link"})
    if apply and updates:
        verify(root)
        for path, data, uid in updates:
            write_json(path, {**data, "uid": uid})
    return {"changes": len(updates), "applied": apply, "counts": dict(Counter(r["status"] for r in rows)), "records": rows}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("workspace", type=Path)
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    print(json.dumps(audit(args.workspace, args.apply), ensure_ascii=False, indent=2))
