"""Список серверов, к которым подключается эта машина. Пароль не хранится, только токен."""
from __future__ import annotations

import json
import os
import secrets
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
    entry = {"name": name or urlsplit(url).hostname, "url": url, "verify": verify, "token": None, "token_id": None, "user": None, "role": None}
    if info["auth_required"]:
        if not user or not password:
            raise ConnectError("серверу нужны имя и пароль")
        r = httpx.post(f"{url}/api/v1/auth/token", json={"name": user, "password": password, "title": socket.gethostname()}, timeout=20, verify=verify)
        if r.status_code != 201:
            raise ConnectError(r.json().get("detail", "вход не выполнен"))
        d = r.json()
        entry |= {"token": d["token"], "token_id": d.get("id"), "user": d["user"], "role": d["role"]}
    return _store(entry)


def _store(entry: dict) -> dict:
    data = load()
    data["servers"] = [s for s in data["servers"] if s["name"] != entry["name"] and s["url"] != entry["url"]] + [entry]
    data["current"] = entry["name"]
    private_json(store_path(), data)
    return public(entry)


def _said(r: httpx.Response) -> dict:
    try:
        d = r.json()
    except ValueError as e:
        raise ConnectError("сервер ответил непонятно: возможно, на нём прежняя сборка SpinalAtlas") from e
    if r.is_error:
        raise ConnectError(d.get("detail") if isinstance(d.get("detail"), str) else "сервер не принял просьбу")
    return d


def ask(url: str, name: str | None = None, verify: bool = True) -> dict:
    """Просит сервер о подключении без пароля. Секрет остаётся здесь: по нему заберём ответ."""
    url = normal_url(url)
    info = probe(url, verify)
    name = name or urlsplit(url).hostname
    if not info["auth_required"]:
        return {"state": "allowed", "connection": _store({"name": name, "url": url, "verify": verify, "token": None, "user": None, "role": None})}
    secret, title = secrets.token_urlsafe(32), socket.gethostname()[:80] or "компьютер"
    try:
        d = _said(httpx.post(f"{url}/api/v1/pairing", json={"title": title, "secret": secret}, timeout=20, verify=verify))
    except httpx.TransportError as e:
        raise ConnectError(f"сервер {url} не отвечает: {e}") from e
    return {"state": "waiting", "id": d["id"], "code": d["code"], "live_s": d["live_s"], "_": {"url": url, "name": name, "verify": verify, "secret": secret, "title": title}}


def answer(i: str, p: dict) -> dict:
    """Решение администратора. Разрешено — подключение сохраняется."""
    try:
        d = _said(httpx.post(f"{p['url']}/api/v1/pairing/{i}/answer", json={"title": p["title"], "secret": p["secret"]}, timeout=20, verify=p["verify"]))
    except httpx.TransportError:
        return {"state": "waiting"}  # связь пропала на миг: просьба ещё живёт
    if d["state"] != "allowed":
        return {"state": d["state"]}
    return {"state": "allowed", "connection": _store({"name": p["name"], "url": p["url"], "verify": p["verify"], "token": d["token"], "token_id": d.get("id"), "user": d["user"], "role": d["role"]})}


def remove(name: str) -> None:
    data = load()
    gone = find(name)
    if gone["token"]:  # отзываем только собственный токен этого подключения, если сервер доступен
        try:
            h = {"authorization": f"Bearer {gone['token']}"}
            if tid := gone.get("token_id"):
                httpx.delete(f"{gone['url']}/api/v1/auth/tokens/{tid}", headers=h, timeout=5, verify=gone["verify"])
            else:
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
    return {k: v for k, v in s.items() if k not in ("token", "token_id")}
