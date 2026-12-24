"""Страницы интерфейса: собранные файлы из spinalatlas/web. Общая часть сервера и клиента."""
from __future__ import annotations

from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse

from .access import LOCAL_HOSTS, foreign_origin, host_name

WEB = Path(__file__).resolve().parents[1] / "web"
CSP = ("default-src 'self'; img-src 'self' data: blob:; style-src 'self' 'unsafe-inline'; script-src 'self'; connect-src 'self'; frame-src 'self'; "
       "object-src 'none'; base-uri 'none'; form-action 'self'; frame-ancestors 'self'")
NO_WEB = "<!doctype html><meta charset=utf-8><title>SpinalAtlas</title><p>Интерфейс не собран. Выполните <code>npm ci && npm run build</code> в папке frontend."


def guard(app: FastAPI, local_only) -> None:
    """Защита, одинаковая для сервера и клиента. local_only() — сервер открыт только на этой машине."""
    from fastapi.responses import JSONResponse

    @app.middleware("http")
    async def protect(request: Request, call_next):
        # Чужой сайт может направить своё имя на 127.0.0.1 и обратиться к локальной системе без входа
        if local_only() and host_name(request) not in LOCAL_HOSTS | {"testserver"}:
            return JSONResponse({"detail": "обращайтесь по адресу 127.0.0.1 или localhost"}, status_code=421)
        if foreign_origin(request):
            return JSONResponse({"detail": "запрос с чужой страницы отклонён"}, status_code=403)
        r = await call_next(request)
        r.headers.setdefault("Content-Security-Policy", CSP)
        r.headers.setdefault("X-Content-Type-Options", "nosniff")
        r.headers.setdefault("X-Frame-Options", "SAMEORIGIN")
        r.headers.setdefault("Referrer-Policy", "same-origin")
        if request.url.path.startswith("/api/"):
            r.headers.setdefault("Cache-Control", "no-store")
        return r


def pages(app: FastAPI) -> None:
    """Файлы интерфейса; любой другой адрес открывает главную страницу, дальше решает сам интерфейс."""
    @app.get("/{path:path}", include_in_schema=False)
    def page(path: str):
        if path.startswith("api/"):
            raise HTTPException(404, "нет такого адреса")
        p = (WEB / path).resolve()
        if path and p.is_relative_to(WEB) and p.is_file():
            forever = path.startswith("assets/")
            return FileResponse(p, headers={"Cache-Control": "public, max-age=31536000, immutable" if forever else "no-cache"})
        index = WEB / "index.html"
        return FileResponse(index, headers={"Cache-Control": "no-cache"}) if index.exists() else HTMLResponse(NO_WEB)
