"""Токены. Полный (internal) знают только процессы этой машины, вычислителям других машин выдаются отдельные."""
from __future__ import annotations

import hashlib
import hmac
import json
import logging
import os
import secrets
import sys
import uuid
from pathlib import Path

from .store import Queue

log = logging.getLogger("spinalatlas.secrets")


def restrict_file(path: Path) -> None:
    """Ограничивает доступ к секретному файлу только владельцем (POSIX 0600, Windows protected DACL)."""
    if sys.platform != "win32":
        os.chmod(path, 0o600)
        return
    try:
        import ctypes
        from ctypes import wintypes

        advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

        TOKEN_QUERY = 0x0008
        TokenUser = 1
        SDDL_REVISION_1 = 1
        SE_FILE_OBJECT = 1
        DACL_SECURITY_INFORMATION = 0x00000004
        PROTECTED_DACL_SECURITY_INFORMATION = 0x80000000

        token = wintypes.HANDLE()
        if not advapi32.OpenProcessToken(kernel32.GetCurrentProcess(), TOKEN_QUERY, ctypes.byref(token)):
            return
        try:
            size = wintypes.DWORD(0)
            advapi32.GetTokenInformation(token, TokenUser, None, 0, ctypes.byref(size))
            buf = ctypes.create_string_buffer(size.value)
            if not advapi32.GetTokenInformation(token, TokenUser, buf, size, ctypes.byref(size)):
                return
            sid_ptr = ctypes.c_void_p.from_buffer(buf)
            sid_str = wintypes.LPWSTR()
            advapi32.ConvertSidToStringSidW.argtypes = [ctypes.c_void_p, ctypes.POINTER(wintypes.LPWSTR)]
            advapi32.ConvertSidToStringSidW.restype = wintypes.BOOL
            if not advapi32.ConvertSidToStringSidW(sid_ptr, ctypes.byref(sid_str)):
                return
            try:
                user_sid = sid_str.value
            finally:
                kernel32.LocalFree(sid_str)
        finally:
            kernel32.CloseHandle(token)

        sddl = f"D:P(A;;FA;;;SY)(A;;FA;;;{user_sid})"
        sd = ctypes.c_void_p()
        advapi32.ConvertStringSecurityDescriptorToSecurityDescriptorW.argtypes = [
            wintypes.LPCWSTR, wintypes.DWORD, ctypes.POINTER(ctypes.c_void_p), ctypes.POINTER(wintypes.ULONG),
        ]
        advapi32.ConvertStringSecurityDescriptorToSecurityDescriptorW.restype = wintypes.BOOL
        if not advapi32.ConvertStringSecurityDescriptorToSecurityDescriptorW(sddl, SDDL_REVISION_1, ctypes.byref(sd), None):
            return
        try:
            present = wintypes.BOOL()
            dacl = ctypes.c_void_p()
            defaulted = wintypes.BOOL()
            advapi32.GetSecurityDescriptorDacl.argtypes = [
                ctypes.c_void_p, ctypes.POINTER(wintypes.BOOL), ctypes.POINTER(ctypes.c_void_p), ctypes.POINTER(wintypes.BOOL),
            ]
            advapi32.GetSecurityDescriptorDacl.restype = wintypes.BOOL
            if not advapi32.GetSecurityDescriptorDacl(sd, ctypes.byref(present), ctypes.byref(dacl), ctypes.byref(defaulted)) or not present.value:
                return
            advapi32.SetNamedSecurityInfoW.argtypes = [
                wintypes.LPWSTR, wintypes.DWORD, wintypes.DWORD,
                ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p,
            ]
            advapi32.SetNamedSecurityInfoW.restype = wintypes.DWORD
            rc = advapi32.SetNamedSecurityInfoW(
                str(path), SE_FILE_OBJECT, DACL_SECURITY_INFORMATION | PROTECTED_DACL_SECURITY_INFORMATION,
                None, None, dacl, None,
            )
            if rc != 0:
                log.warning("не удалось ограничить права NTFS для %s (код %s)", path, rc)
        finally:
            kernel32.LocalFree(sd)
    except OSError as e:
        log.warning("не удалось ограничить права NTFS для %s: %s", path, e)


def private_json(path: Path, data: dict) -> None:
    """Файл, который может читать только владелец (POSIX 0600, Windows protected DACL)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.{uuid.uuid4().hex[:8]}.tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=1)
        os.replace(tmp, path)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise
    restrict_file(path)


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
