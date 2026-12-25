"""Браузер оборвал соединение (закрыли вкладку, ушли со страницы): на Windows это не должно оставлять следов."""
import asyncio
import logging
import socket
import struct
import sys

import pytest

from spinalatlas.service.resets import finish_reset_connections

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="ошибка есть только в asyncio на Windows")


def test_reset_connection_is_closed_to_the_end(caplog):
    finish_reset_connections()
    finish_reset_connections()  # второй вызов ничего не меняет
    seen = []

    class Answer(asyncio.Protocol):
        def connection_made(self, transport):
            self.t = transport
            seen.append(self)
            self.lost = 0

        def data_received(self, data):
            self.t.write(b"ok")

        def connection_lost(self, exc):
            self.lost += 1

    async def run():
        server = await asyncio.get_running_loop().create_server(Answer, "127.0.0.1", 0)
        port = server.sockets[0].getsockname()[1]
        for _ in range(8):
            c = socket.create_connection(("127.0.0.1", port))
            c.sendall(b"GET")
            await asyncio.sleep(0.05)
            c.recv(1)
            c.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("hh", 1, 0))
            c.shutdown(socket.SHUT_WR)  # сначала конец передачи, следом обрыв: так закрывает браузер
            c.close()
            await asyncio.sleep(0.05)
        server.close()
        await asyncio.wait_for(server.wait_closed(), 5)
    with caplog.at_level(logging.ERROR, "asyncio"):
        asyncio.run(run())
    assert len(seen) == 8 and all(q.lost == 1 for q in seen)
    assert not caplog.records
