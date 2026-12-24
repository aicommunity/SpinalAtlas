"""Токены. Полный (internal) знают только процессы этой машины, вычислителям других машин выдаются отдельные."""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import secrets
import uuid
from pathlib import Path

from .store import Queue


def private_json(path: Path, data: dict) -> None:
    """Файл, который может читать только владелец (на Windows он лежит в папке пользователя)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
    os.replace(tmp, path)


def internal_token(workspace: Path) -> str:
    p = workspace / "state" / "secrets.json"
    if p.exists():
        return json.loads(p.read_text(encoding="utf-8"))["internal"]
    token = secrets.token_urlsafe(32)
    private_json(p, {"internal": token, "session": secrets.token_urlsafe(32)})
    return token


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def create_worker_token(q: Queue, name: str, created_by: str) -> dict:
    """Токен показывается один раз, в базе остаётся только его хэш."""
    token, tid = "saw_" + secrets.token_urlsafe(32), uuid.uuid4().hex[:12]
    with q._tx() as db:
        db.execute("INSERT INTO worker_tokens VALUES (?,?,?,?,?,0)", (tid, name[:80], _hash(token), created_by, q.clock()))
    return {"id": tid, "name": name[:80], "token": token}


def worker_tokens(q: Queue) -> list[dict]:
    with q._lock:
        return [dict(r) for r in q._db.execute("SELECT id, name, created_by, created_at, revoked FROM worker_tokens ORDER BY created_at DESC")]


def revoke_worker_token(q: Queue, token_id: str) -> None:
    with q._tx() as db:
        db.execute("UPDATE worker_tokens SET revoked=1 WHERE id=?", (token_id,))


def check_worker_token(q: Queue, token: str) -> str | None:
    h = _hash(token)
    with q._lock:
        rows = q._db.execute("SELECT id, hash FROM worker_tokens WHERE revoked=0").fetchall()
    return next((r["id"] for r in rows if hmac.compare_digest(r["hash"], h)), None)
