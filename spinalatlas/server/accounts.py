"""Учётные записи и токены клиентов. Хранение паролей и защита входа — по образцу EvilEye (api/security.py)."""
from __future__ import annotations

import hashlib
import hmac
import os
import re
import secrets
import sqlite3
import threading
import time
import uuid
from collections import deque
from contextlib import contextmanager
from pathlib import Path

ROLES = {
    "observer": "наблюдатель",
    "researcher": "исследователь",
    "admin": "администратор",
}
RANK = {"observer": 0, "researcher": 1, "admin": 2}
NAME = re.compile(r"^[\w.@-]{2,64}$")
FIRST_LOGIN = "first-login.txt"
ITERATIONS = 390_000

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
  name TEXT PRIMARY KEY COLLATE NOCASE, role TEXT NOT NULL, password TEXT NOT NULL, must_change INTEGER NOT NULL, disabled INTEGER NOT NULL DEFAULT 0,
  version INTEGER NOT NULL DEFAULT 1, created_at REAL NOT NULL, last_login REAL);
CREATE TABLE IF NOT EXISTS tokens (
  id TEXT PRIMARY KEY, user TEXT NOT NULL COLLATE NOCASE, title TEXT NOT NULL, hash TEXT NOT NULL UNIQUE, created_at REAL NOT NULL, last_used REAL);
"""


class AccountError(ValueError):
    pass


def hash_password(password: str, salt: str | None = None, iterations: int = ITERATIONS) -> str:
    salt = salt or os.urandom(16).hex()
    return f"pbkdf2_sha256${iterations}${salt}${hashlib.pbkdf2_hmac('sha256', password.encode(), salt.encode(), iterations).hex()}"


def verify_password(password: str, encoded: str) -> bool:
    kind, n, salt, want = encoded.split("$", 3)
    return kind == "pbkdf2_sha256" and hmac.compare_digest(hashlib.pbkdf2_hmac("sha256", password.encode(), salt.encode(), int(n)).hex(), want)


_DUMMY = hash_password("нет такого пользователя", "00")


class Throttle:
    """Не больше limit неудач с одного адреса за window секунд, затем пауза."""

    def __init__(self, limit: int = 10, window: float = 300, clock=time.monotonic):
        self.limit, self.window, self.clock = limit, window, clock
        self._fails: dict[str, deque] = {}
        self._lock = threading.Lock()

    def _recent(self, key: str) -> deque:
        d = self._fails.setdefault(key, deque())
        while d and d[0] < self.clock() - self.window:
            d.popleft()
        return d

    def blocked(self, key: str) -> bool:
        with self._lock:
            return len(self._recent(key)) >= self.limit

    def fail(self, key: str) -> None:
        with self._lock:
            self._recent(key).append(self.clock())
            if len(self._fails) > 10_000:
                self._fails = {k: v for k, v in self._fails.items() if v}

    def ok(self, key: str) -> None:
        with self._lock:
            self._fails.pop(key, None)


class Accounts:
    def __init__(self, state: Path):
        self.state = Path(state)
        self.state.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._db = sqlite3.connect(self.state / "accounts.sqlite", check_same_thread=False, isolation_level=None, timeout=15)
        self._db.row_factory = sqlite3.Row
        self._db.execute("PRAGMA journal_mode=WAL")
        self._db.executescript(SCHEMA)

    def close(self) -> None:
        self._db.close()

    @contextmanager
    def _tx(self):
        with self._lock:
            self._db.execute("BEGIN IMMEDIATE")
            try:
                yield self._db
            except BaseException:
                self._db.execute("ROLLBACK")
                raise
            self._db.execute("COMMIT")

    def _user(self, name: str) -> sqlite3.Row | None:
        with self._lock:
            return self._db.execute("SELECT * FROM users WHERE name=?", (name,)).fetchone()

    @staticmethod
    def _public(r) -> dict:
        return {"name": r["name"], "role": r["role"], "must_change": bool(r["must_change"]), "disabled": bool(r["disabled"]), "created_at": r["created_at"], "last_login": r["last_login"]}

    def users(self) -> list[dict]:
        with self._lock:
            return [self._public(r) for r in self._db.execute("SELECT * FROM users ORDER BY name")]

    def bootstrap(self) -> Path | None:
        """При первом запуске создаёт администратора. Пароль лежит в файле, в журнал он не попадает."""
        if self.users():
            return None
        password = secrets.token_urlsafe(12)
        self.create("admin", password, "admin", must_change=True)
        note = self.state / FIRST_LOGIN
        fd = os.open(note, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(f"Первый вход в SpinalAtlas\nИмя: admin\nПароль: {password}\n\nПосле смены пароля этот файл удалится сам.\n")
        from ..orchestrator.secrets import restrict_file
        restrict_file(note)
        return note

    @staticmethod
    def _check_password(password: str) -> None:
        if len(password) < 8:
            raise AccountError("пароль должен быть не короче 8 знаков")

    def create(self, name: str, password: str, role: str, must_change: bool = True) -> dict:
        if not NAME.match(name):
            raise AccountError("имя: от 2 до 64 букв, цифр и знаков . _ - @")
        if role not in ROLES:
            raise AccountError("нет такой роли")
        self._check_password(password)
        try:
            with self._tx() as db:
                db.execute("INSERT INTO users (name, role, password, must_change, created_at) VALUES (?,?,?,?,?)", (name, role, hash_password(password), int(must_change), time.time()))
        except sqlite3.IntegrityError as e:
            raise AccountError("такое имя уже есть") from e
        return self._public(self._user(name))

    def update(self, name: str, role: str | None = None, disabled: bool | None = None, password: str | None = None) -> dict:
        if self._user(name) is None:
            raise AccountError("нет такого пользователя")
        if role is not None and role not in ROLES:
            raise AccountError("нет такой роли")
        if password is not None:
            self._check_password(password)
        with self._tx() as db:
            if role is not None:
                db.execute("UPDATE users SET role=? WHERE name=?", (role, name))
            if disabled is not None:
                db.execute("UPDATE users SET disabled=?, version=version+1 WHERE name=?", (int(disabled), name))
            if password is not None:
                db.execute("UPDATE users SET password=?, must_change=1, version=version+1 WHERE name=?", (hash_password(password), name))
                db.execute("DELETE FROM tokens WHERE user=?", (name,))
            self._keep_admin(db)
        return self._public(self._user(name))

    def delete(self, name: str) -> None:
        with self._tx() as db:
            if not db.execute("DELETE FROM users WHERE name=?", (name,)).rowcount:
                raise AccountError("нет такого пользователя")
            db.execute("DELETE FROM tokens WHERE user=?", (name,))
            self._keep_admin(db)

    @staticmethod
    def _keep_admin(db) -> None:
        if not db.execute("SELECT 1 FROM users WHERE role='admin' AND disabled=0").fetchone():
            raise AccountError("должен остаться хотя бы один действующий администратор")

    # --- вход ---
    def login(self, name: str, password: str) -> dict | None:
        r = self._user(name)
        # Проверка идёт и для несуществующего имени, чтобы по времени ответа нельзя было узнать, есть ли оно
        good = verify_password(password, r["password"] if r is not None else _DUMMY)
        if r is None or not good or r["disabled"]:
            return None
        with self._tx() as db:
            db.execute("UPDATE users SET last_login=? WHERE name=?", (time.time(), r["name"]))
        return {**self._public(r), "version": r["version"]}

    def session(self, name: str, version: int) -> dict | None:
        """Действующий пользователь по данным из cookie. Отключение и смена пароля прекращают старые входы."""
        r = self._user(name)
        return self._public(r) if r is not None and not r["disabled"] and r["version"] == version else None

    def change_password(self, name: str, old: str, new: str) -> int:
        r = self._user(name)
        if r is None or not verify_password(old, r["password"]):
            raise AccountError("прежний пароль неверен")
        if old == new:
            raise AccountError("новый пароль совпадает с прежним")
        self._check_password(new)
        with self._tx() as db:
            db.execute("UPDATE users SET password=?, must_change=0, version=version+1 WHERE name=?", (hash_password(new), r["name"]))
        if r["name"].lower() == "admin":
            (self.state / FIRST_LOGIN).unlink(missing_ok=True)
        return r["version"] + 1

    # --- токены клиентов ---
    def create_token(self, name: str, title: str) -> dict:
        token, tid = "sat_" + secrets.token_urlsafe(32), uuid.uuid4().hex[:12]
        with self._tx() as db:
            db.execute("INSERT INTO tokens (id, user, title, hash, created_at) VALUES (?,?,?,?,?)", (tid, name, title[:80], hashlib.sha256(token.encode()).hexdigest(), time.time()))
        return {"id": tid, "title": title[:80], "token": token}

    def tokens(self, name: str) -> list[dict]:
        with self._lock:
            return [dict(r) for r in self._db.execute("SELECT id, title, created_at, last_used FROM tokens WHERE user=? ORDER BY created_at DESC", (name,))]

    def delete_token(self, name: str, token_id: str) -> None:
        with self._tx() as db:
            db.execute("DELETE FROM tokens WHERE id=? AND user=?", (token_id, name))

    def by_token(self, token: str) -> dict | None:
        with self._lock:
            t = self._db.execute("SELECT id, user, last_used FROM tokens WHERE hash=?", (hashlib.sha256(token.encode()).hexdigest(),)).fetchone()
        r = self._user(t["user"]) if t else None
        if r is None or r["disabled"]:
            return None
        if (t["last_used"] or 0) < time.time() - 60:
            with self._tx() as db:
                db.execute("UPDATE tokens SET last_used=? WHERE id=?", (time.time(), t["id"]))
        return self._public(r)
