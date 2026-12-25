"""Обрыв соединения браузером на Windows: закрыть его до конца, а не оставить висеть с ошибкой в журнале.

asyncio на Windows при закрытии соединения вызывает shutdown(), и если браузер уже оборвал связь, тот бросает
ConnectionResetError. Остаток закрытия тогда не выполняется: сокет открыт, сервер считает соединение живым и ждёт его при
остановке. Проверено на Python 3.12 и 3.13, см. tests/system/test_resets.py.
"""
from __future__ import annotations

import asyncio
import sys


def finish_reset_connections() -> None:
    if sys.platform != "win32":
        return
    from asyncio import proactor_events
    pipe = proactor_events._ProactorBasePipeTransport
    if getattr(pipe, "_spinalatlas", False):
        return
    original = pipe._call_connection_lost

    def lost(self, exc):
        try:
            original(self, exc)
        except (ConnectionResetError, ConnectionAbortedError):
            if self._sock is None:
                return
            self._sock.close()  # у закрытого сокета asyncio пропускает shutdown и доводит закрытие до конца
            self._protocol = asyncio.Protocol()  # настоящему протоколу о потере связи уже сказано
            original(self, exc)
    pipe._call_connection_lost = lost
    pipe._spinalatlas = True
