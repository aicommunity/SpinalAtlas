"""Доступ с других компьютеров: по каким адресам видна эта машина и как открыть порт."""
from __future__ import annotations

import socket
import sys

import psutil

from ..service.discovery import PORT

INNER = ("docker", "br-", "veth", "virbr", "vmnet", "lxc", "vethernet", "vmware", "virtualbox")  # сети внутри самой машины
RESTART = "state/server.restart"  # просьба надзирателю перезапустить только страницы


def _main_address() -> str:
    """Адрес, с которого машина ходит в сеть. Ничего не отправляет: для UDP достаточно выбрать маршрут."""
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        try:
            s.connect(("10.255.255.255", 1))
            return s.getsockname()[0]
        except OSError:
            return ""


def own(ip: str) -> bool:
    """Это обращение самой машины к себе по сетевому адресу."""
    return any(a.address == ip for q in psutil.net_if_addrs().values() for a in q)


def addresses() -> list[str]:
    """Адреса IPv4, по которым машину видно соседям, основной — первым. Внутренние сети Docker и виртуальных машин не показываются."""
    up = {n for n, v in psutil.net_if_stats().items() if v.isup}
    found = [a.address for n, q in psutil.net_if_addrs().items() if n in up and not n.lower().startswith(INNER) for a in q if a.family == socket.AF_INET]
    found = [a for a in dict.fromkeys(found) if not a.startswith(("127.", "169.254."))]
    first = _main_address()
    return sorted(found, key=lambda a: a != first)


def firewall_command(port: int) -> str:
    if sys.platform == "win32":
        rule = "New-NetFirewallRule -DisplayName {} -Direction Inbound -Protocol {} -LocalPort {} -Action Allow -Profile Private,Domain"
        return f"{rule.format('SpinalAtlas', 'TCP', port)}; {rule.format('SpinalAtlasSearch', 'UDP', PORT)}"
    return f"sudo ufw allow {port}/tcp && sudo ufw allow {PORT}/udp"
