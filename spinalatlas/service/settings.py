"""Настройки сервера: файл server.yaml в рабочем пространстве."""
from __future__ import annotations

import ipaddress
import os
from pathlib import Path
from typing import Optional

import yaml
from pydantic import BaseModel, ConfigDict, Field


class Settings(BaseModel):
    model_config = ConfigDict(extra="forbid")
    host: str = Field("127.0.0.1", description="Адрес, на котором открыт веб-интерфейс. 0.0.0.0 — доступ с других машин")
    port: int = Field(8420, ge=1, le=65535)
    orchestrator_port: int = Field(8421, ge=1, le=65535, description="Только для этой машины")
    cpu_slots: int = Field(default_factory=lambda: max(1, min(4, (os.cpu_count() or 2) // 4)), ge=0, le=64, description="Сколько обычных задач считать сразу")
    nets: bool = Field(True, description="Выполнять задачи с нейросетями, если они установлены")
    auth: Optional[bool] = Field(None, description="Требовать вход. Без значения — требуется, когда сервер доступен из сети")
    discoverable: bool = Field(True, description="Отвечать, когда другие компьютеры ищут серверы SpinalAtlas в локальной сети. Действует, только если сервер открыт в сеть")
    ssl_certfile: Optional[str] = None
    ssl_keyfile: Optional[str] = None
    training: bool = Field(False, description="Учебная копия: доступ из сети только изображается")
    max_upload_mb: int = Field(2048, ge=1)
    max_archive_mb: int = Field(8192, ge=1, description="Предельный размер загружаемого архива проектов, МБ")
    trusted_proxies: list[str] = Field(default_factory=list, description="IP или подсети CIDR доверенных обратных прокси")

    @property
    def local(self) -> bool:
        if self.host == "localhost":
            return True
        try:
            return ipaddress.ip_address(self.host).is_loopback
        except ValueError:
            return False

    @property
    def auth_required(self) -> bool:
        return self.auth if self.auth is not None else not self.local

    def check(self) -> None:
        if not self.local and self.auth is False:
            raise ValueError("сервер, доступный из сети, нельзя запустить без входа (auth: false)")
        if bool(self.ssl_certfile) != bool(self.ssl_keyfile):
            raise ValueError("для HTTPS нужны оба файла: ssl_certfile и ssl_keyfile")

    @property
    def url(self) -> str:
        host = "127.0.0.1" if self.host in ("0.0.0.0", "::", "localhost") else self.host
        return f"{'https' if self.ssl_certfile else 'http'}://{host}:{self.port}"


def load(workspace: Path, **override) -> Settings:
    p = workspace / "server.yaml"
    data = yaml.safe_load(p.read_text(encoding="utf-8")) if p.exists() else {}
    s = Settings.model_validate({**(data or {}), **{k: v for k, v in override.items() if v is not None}})
    s.check()
    return s


def save(workspace: Path, s: Settings) -> None:
    text = yaml.safe_dump(s.model_dump(exclude_defaults=True), allow_unicode=True, sort_keys=False)
    (workspace / "server.yaml").write_text(text if text.strip() != "{}" else "# значения по умолчанию\n", encoding="utf-8")
