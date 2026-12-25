"""Поиск серверов SpinalAtlas в локальной сети.

Клиент рассылает по своей сети короткий вопрос (UDP), открытые в сеть серверы отвечают ему своим именем и адресом. Ни имён
пользователей, ни названий проектов в ответе нет. Сервер, работающий только на своём компьютере, не отвечает.
"""
from __future__ import annotations

import json
import logging
import secrets
import socket
import threading
import time
from collections import deque

import psutil

PORT = 48420  # общий для всех серверов, свой порт каждый сообщает в ответе
ASK = "spinalatlas?"
log = logging.getLogger("spinalatlas.discovery")


def broadcasts() -> list[tuple[str, str]]:
    """Свой адрес и широковещательный адрес каждой сети этой машины."""
    from ..server.network import INNER
    up = {n for n, v in psutil.net_if_stats().items() if v.isup}
    found = []
    for name, rows in psutil.net_if_addrs().items():
        for a in rows if name in up and not name.lower().startswith(INNER) else []:
            if a.family == socket.AF_INET and a.netmask and not a.address.startswith(("127.", "169.254.")):
                ip, mask = (int.from_bytes(socket.inet_aton(v), "big") for v in (a.address, a.netmask))
                found.append((a.address, socket.inet_ntoa((ip | ~mask & 0xFFFFFFFF).to_bytes(4, "big"))))
    return found


class Beacon:
    """Отвечает на вопросы о сервере. about() — что сообщить."""

    def __init__(self, about, port: int = PORT, host: str = ""):
        self.about, self.stopping, self.recent = about, threading.Event(), deque(maxlen=60)
        self.s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)  # на одной машине может быть несколько серверов
        self.s.bind((host, port))
        self.s.settimeout(0.5)
        self.port = self.s.getsockname()[1]
        self.thread = threading.Thread(target=self._run, daemon=True, name="beacon")
        self.thread.start()

    def _run(self) -> None:
        while not self.stopping.is_set():
            try:
                data, who = self.s.recvfrom(256)
            except TimeoutError:
                continue
            except OSError:
                if self.stopping.is_set():
                    return
                time.sleep(0.2)  # Windows сообщает так о том, что прежний ответ никто не принял
                continue
            word, _, nonce = data.decode("ascii", "replace").partition(" ")
            now = time.monotonic()
            if word != ASK or not 8 <= len(nonce) <= 32 or (len(self.recent) == self.recent.maxlen and now - self.recent[0] < 10):
                continue
            self.recent.append(now)
            try:
                self.s.sendto(json.dumps({**self.about(), "nonce": nonce}).encode(), who)
            except OSError:
                pass

    def close(self) -> None:
        self.stopping.set()
        self.s.close()
        self.thread.join(2)


def find(wait_s: float = 1.6, port: int = PORT, targets: list[tuple[str, str]] | None = None) -> list[dict]:
    """Серверы, которые ответили за wait_s. Ответы без нашего случайного числа отбрасываются."""
    nonce, socks, out = secrets.token_hex(8), [], {}
    for own, to in targets if targets is not None else broadcasts():
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            s.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
            s.bind((own, 0))
            s.settimeout(0.05)
            socks.append((s, to))
        except OSError:
            s.close()
    end, ask = time.monotonic() + wait_s, [0.0, wait_s / 3]
    begun = time.monotonic()
    try:
        while time.monotonic() < end and socks:
            if ask and time.monotonic() - begun >= ask[0]:  # второй раз — на случай потерянного пакета
                ask.pop(0)
                for s, to in socks:
                    try:
                        s.sendto(f"{ASK} {nonce}".encode(), (to, port))
                    except OSError:
                        pass
            for s, _ in socks:
                try:
                    data, who = s.recvfrom(2048)
                    d = json.loads(data)
                    if d["service"] != "spinalatlas" or d["nonce"] != nonce or d["scheme"] not in ("http", "https"):
                        continue
                    url = f"{d['scheme']}://{who[0]}:{int(d['port'])}"
                    out.setdefault((str(d["id"]), int(d["port"])), {"url": url, "name": str(d["name"])[:80], "version": str(d["version"])[:40], "build": str(d["build"])[:60], "id": str(d["id"])[:80]})
                except (OSError, ValueError, KeyError, TypeError):
                    continue
    finally:
        for s, _ in socks:
            s.close()
    return sorted(out.values(), key=lambda d: d["name"].casefold())
