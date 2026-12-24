"""Список серверов, к которым подключается эта машина. Пароль не хранится, только токен."""
from __future__ import annotations

import json
import os
import socket
from pathlib import Path
from urllib.parse import urlsplit

import httpx
from platformdirs import user_config_path

from ..orchestrator.secrets import private_json


class ConnectError(RuntimeError):
    pass


def store_path() -> Path:
    if os.environ.get("SPINALATLAS_CONFIG"):
        return Path(os.environ["SPINALATLAS_CONFIG"]) / "connections.json"
    return user_config_path("SpinalAtlas", appauthor=False) / "connections.json"


def load() -> dict:
    try:
        return json.loads(store_path().read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {"current": None, "servers": []}


def normal_url(url: str) -> str:
    url = url.strip().rstrip("/")
    if "://" not in url:
        url = "http://" + url
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.hostname or parts.username or parts.path or parts.query:
        raise ConnectError("адрес сервера должен быть вида http://имя:8420")
    if parts.port is None and parts.scheme == "http":
        url += ":8420"
    return url


def probe(url: str, verify: bool = True) -> dict:
    """Проверяет, что по адресу отвечает SpinalAtlas."""
    try:
        r = httpx.get(f"{url}/api/v1/health", timeout=8, verify=verify)
        d = r.json()
    except httpx.TransportError as e:
        raise ConnectError(f"сервер {url} не отвечает: {e}") from e
    except ValueError as e:
        raise ConnectError(f"по адресу {url} отвечает не SpinalAtlas") from e
    if d.get("service") != "spinalatlas":
        raise ConnectError(f"по адресу {url} отвечает не SpinalAtlas")
    if d.get("mode") == "client":
        raise ConnectError("это тоже клиент: укажите адрес самого сервера")
    return d


def add(url: str, name: str | None = None, user: str | None = None, password: str | None = None, verify: bool = True) -> dict:
    url = normal_url(url)
    info = probe(url, verify)
    entry = {"name": name or urlsplit(url).hostname, "url": url, "verify": verify, "token": None, "user": None, "role": None}
    if info["auth_required"]:
        if not user or not password:
            raise ConnectError("серверу нужны имя и пароль")
        r = httpx.post(f"{url}/api/v1/auth/token", json={"name": user, "password": password, "title": socket.gethostname()}, timeout=20, verify=verify)
        if r.status_code != 201:
            raise ConnectError(r.json().get("detail", "вход не выполнен"))
        d = r.json()
        entry |= {"token": d["token"], "user": d["user"], "role": d["role"]}
    data = load()
    data["servers"] = [s for s in data["servers"] if s["name"] != entry["name"] and s["url"] != url] + [entry]
    data["current"] = entry["name"]
    private_json(store_path(), data)
    return public(entry)


def remove(name: str) -> None:
    data = load()
    gone = find(name)
    if gone["token"]:  # отзываем токен на сервере, если он доступен
        try:
            h = {"authorization": f"Bearer {gone['token']}"}
            for t in httpx.get(f"{gone['url']}/api/v1/auth/tokens", headers=h, timeout=5, verify=gone["verify"]).json():
                if t["title"] == socket.gethostname():
                    httpx.delete(f"{gone['url']}/api/v1/auth/tokens/{t['id']}", headers=h, timeout=5, verify=gone["verify"])
        except (httpx.TransportError, ValueError, KeyError, TypeError):
            pass
    data["servers"] = [s for s in data["servers"] if s["name"] != name]
    if data["current"] == name:
        data["current"] = data["servers"][0]["name"] if data["servers"] else None
    private_json(store_path(), data)


def select(name: str) -> None:
    find(name)
    private_json(store_path(), {**load(), "current": name})


def find(name: str) -> dict:
    s = next((s for s in load()["servers"] if s["name"] == name), None)
    if s is None:
        raise ConnectError(f"нет подключения «{name}»")
    return s


def current() -> dict | None:
    data = load()
    return next((s for s in data["servers"] if s["name"] == data["current"]), None)


def public(s: dict) -> dict:
    return {k: v for k, v in s.items() if k != "token"}
