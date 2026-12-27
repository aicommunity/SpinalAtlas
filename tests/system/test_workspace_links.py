import json
import sqlite3

import pytest

from spinalatlas.server.sections import write_json
from tools.workspace_links import audit
from tools.workspace_snapshot import digest, restore, save, verify


def test_private_copy_and_unambiguous_upgrade(tmp_path):
    ws, copy, target = (tmp_path / name for name in ("source", "snapshot", "recover"))
    write_json(ws / "projects/p/project.json", {"name": "Проект", "created_at": 1})
    for sid in ("a", "b"):
        img = ws / "images" / sid / "i.png"
        img.parent.mkdir(parents=True)
        img.write_bytes(sid.encode())
        write_json(img.with_name("section.json"), {"file": img.name, "sha256": digest(img), "project": "p", "created_at": 2})
    write_json(ws / "state/trash/123-b/image/section.json", {"name": "старый"})
    write_json(ws / "projects/p/series.json", {"order": ["a", "b"]})
    write_json(ws / "annotations/a/conclusion.json", {"job": "lost"})
    write_json(ws / "sources/map.json", {"id": "map"})
    write_json(ws / "state/secrets.json", {"example": True})
    db = sqlite3.connect(ws / "state/queue.sqlite")
    try:
        db.execute("PRAGMA journal_mode=WAL")
        db.execute("CREATE TABLE jobs (id TEXT,section TEXT,state TEXT)")
        db.execute("INSERT INTO jobs VALUES ('one','a','done')")
        db.commit()
        with pytest.raises(ValueError):
            save(ws, ws / "images/child")
        manifest = save(ws, copy)
    finally:
        db.close()
    assert "state/secrets.json" not in manifest
    assert restore(copy, target) == manifest
    with pytest.raises(FileExistsError):
        restore(copy, target)
    before = audit(target)
    assert before["counts"] == {"confirmed": 2, "ambiguous": 1, "missing_link": 2, "missing_result": 1}
    assert verify(target) == manifest
    assert audit(target, True)["changes"] == 2
    assert audit(target, True)["changes"] == 0
    assert audit(target)["records"] == before["records"]
    assert "uid" not in json.loads((target / "images/b/section.json").read_text(encoding="utf-8"))
    assert verify(copy) == manifest
    (copy / "images/a/i.png").write_bytes(b"changed")
    with pytest.raises(ValueError, match="изменились"):
        restore(copy, tmp_path / "bad")
