"""Дочерний процесс вместе со всеми его потомками: после остановки не остаётся ни одного.

Приём взят из SmarTrain (services/learn/process_tree.py): объект задания Windows и группа процессов в POSIX.
"""
from __future__ import annotations

import os
import signal
import subprocess
import sys


def spawn(argv: list[str], **kw) -> subprocess.Popen:
    if sys.platform == "win32":
        kw["creationflags"] = kw.get("creationflags", 0) | subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_NO_WINDOW
    else:
        kw["start_new_session"] = True
    p = subprocess.Popen(argv, **kw)
    if sys.platform == "win32":
        _attach(p)
    return p


def _attach(process: subprocess.Popen) -> None:
    import ctypes
    from ctypes import wintypes

    class Basic(ctypes.Structure):
        _fields_ = [("per_process", ctypes.c_int64), ("per_job", ctypes.c_int64), ("flags", wintypes.DWORD), ("min_ws", ctypes.c_size_t),
                    ("max_ws", ctypes.c_size_t), ("active_limit", wintypes.DWORD), ("affinity", ctypes.c_size_t), ("priority", wintypes.DWORD),
                    ("scheduling", wintypes.DWORD)]

    class Io(ctypes.Structure):
        _fields_ = [(n, ctypes.c_uint64) for n in ("ro", "wo", "oo", "rb", "wb", "ob")]

    class Extended(ctypes.Structure):
        _fields_ = [("basic", Basic), ("io", Io), ("process_mem", ctypes.c_size_t), ("job_mem", ctypes.c_size_t),
                    ("peak_process", ctypes.c_size_t), ("peak_job", ctypes.c_size_t)]

    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.CreateJobObjectW.restype = wintypes.HANDLE
    k.CreateJobObjectW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR]
    k.SetInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
    k.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
    k.CloseHandle.argtypes = [wintypes.HANDLE]
    handle = k.CreateJobObjectW(None, None)
    info = Extended()
    info.basic.flags = 0x2000  # закрытие задания завершает все процессы, в том числе при гибели вычислителя
    if not handle or not k.SetInformationJobObject(handle, 9, ctypes.byref(info), ctypes.sizeof(info)) \
            or not k.AssignProcessToJobObject(handle, int(process._handle)):  # type: ignore[attr-defined]
        error = ctypes.get_last_error()
        if handle:
            k.CloseHandle(handle)
        if process.poll() is not None:  # процесс уже закончился: привязывать нечего
            return
        process.kill()
        process.wait()
        raise ctypes.WinError(error)
    process._tree = (k, handle)  # type: ignore[attr-defined]


def stop(process: subprocess.Popen) -> None:
    """Завершает процесс и всех потомков. Безопасно вызывать и после нормального окончания."""
    tree = getattr(process, "_tree", None)
    if tree is not None:
        process._tree = None  # type: ignore[attr-defined]
        tree[0].CloseHandle(tree[1])
    elif sys.platform != "win32":
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
    if process.poll() is None:
        process.kill()
    process.wait(timeout=15)
