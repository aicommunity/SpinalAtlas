"""Пересылка запроса другому серверу SpinalAtlas: клиентом — на выбранный сервер, курсом — в учебную копию."""
from __future__ import annotations

import httpx
from fastapi import Request
from fastapi.responses import StreamingResponse

PASS_REQUEST = ("content-type", "accept", "range", "if-none-match")
PASS_RESPONSE = ("content-type", "content-length", "content-disposition", "content-range", "accept-ranges", "etag", "cache-control", "content-security-policy", "last-modified", "content-encoding")


async def relay(http: httpx.AsyncClient, request: Request, base: str, prefix: str = "", token: str | None = None) -> StreamingResponse:
    """Адрес собирается заново, чтобы имя пути не могло увести запрос на другой сервер. prefix убирается из начала пути."""
    headers = {k: request.headers[k] for k in PASS_REQUEST if k in request.headers}
    if token:
        headers["authorization"] = f"Bearer {token}"
    raw = request.scope["raw_path"].removeprefix(prefix.encode())
    url = httpx.URL(base).copy_with(raw_path=raw + (b"?" + request.scope["query_string"] if request.scope["query_string"] else b""))
    r = await http.send(http.build_request(request.method, url, headers=headers, content=request.stream() if request.method in ("POST", "PUT", "PATCH") else None), stream=True)

    async def body():
        try:
            async for block in r.aiter_raw():
                yield block
        finally:
            await r.aclose()
    return StreamingResponse(body(), status_code=r.status_code, headers={k: r.headers[k] for k in PASS_RESPONSE if k in r.headers})
