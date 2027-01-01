"""Автозапуск: служба systemd в Linux и задание планировщика в Windows.

По образцу evileye.service_manager. Отличия: две роли (система и вычислитель), несколько копий с разными именами,
мягкая остановка в Windows и никакого изменения настроек пользователя без явного ключа.
"""
from __future__ import annotations

import getpass
import json
import os
import re
import shutil
import subprocess
import sys
from dataclasses import asdict, dataclass
from pathlib import Path
from xml.sax.saxutils import escape

from platformdirs import user_config_path


class ServiceError(RuntimeError):
    pass


@dataclass
class Service:
    name: str
    role: str  # system или worker
    folder: str  # рабочее пространство или папка вычислителя
    args: list[str]
    scope: str = "user"  # user или system
    account: str = ""
    env_file: str = ""
    install_id: str = ""
    install_scope: str = ""  # область установки, не триггер задания
    launcher: str = ""


def _records() -> Path:
    base = Path(os.environ["SPINALATLAS_CONFIG"]) if os.environ.get("SPINALATLAS_CONFIG") else user_config_path("SpinalAtlas", appauthor=False)
    return base / "services"


def check_name(name: str) -> str:
    if not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,40}", name):
        raise ServiceError("имя службы: латинские буквы в нижнем регистре, цифры, дефис")
    return name


def load(name: str) -> Service:
    p = _records() / f"{check_name(name)}.json"
    if not p.is_file():
        raise ServiceError(f"служба {name} не установлена")
    return Service(**json.loads(p.read_text(encoding="utf-8")))


def installed() -> list[Service]:
    return [Service(**json.loads(p.read_text(encoding="utf-8"))) for p in sorted(_records().glob("*.json"))]


def _run(*cmd: str, check: bool = True) -> subprocess.CompletedProcess:
    flags = {"creationflags": subprocess.CREATE_NO_WINDOW} if sys.platform == "win32" else {}
    try:
        r = subprocess.run(cmd, capture_output=True, stdin=subprocess.DEVNULL, timeout=90, **flags)
    except (OSError, subprocess.TimeoutExpired) as e:
        raise ServiceError(f"не выполнилась команда {cmd[0]}: {e}") from e
    enc = "utf-8" if sys.platform != "win32" else "oem"
    r.stdout, r.stderr = r.stdout.decode(enc, "replace").strip(), r.stderr.decode(enc, "replace").strip()
    if check and r.returncode:
        raise ServiceError(f"{' '.join(cmd[:3])}: {r.stderr or r.stdout or r.returncode}")
    return r


# --- Linux ---
def _quote(s: str) -> str:
    return '"' + s.replace("\\", "\\\\").replace('"', '\\"').replace("%", "%%").replace("$", "$$") + '"'


def unit_text(s: Service, python: str = sys.executable) -> str:
    lines = ["[Unit]", f"Description=SpinalAtlas: {'система' if s.role == 'system' else 'вычислитель'}", "After=network-online.target", "Wants=network-online.target", "",
             "[Service]", "Type=simple", f"WorkingDirectory={s.folder.replace('%', '%%')}", "Environment=PYTHONUNBUFFERED=1"]
    if os.environ.get("SPINALATLAS_MODELS"):  # своя папка весов: служба должна знать о ней так же, как консоль
        lines.append(f"Environment={_quote('SPINALATLAS_MODELS=' + os.environ['SPINALATLAS_MODELS']).replace('$$', '$')}")
    if s.env_file:
        lines.append(f"EnvironmentFile={s.env_file.replace('%', '%%')}")
    if s.scope == "system" and s.account:
        lines.append(f"User={s.account}")
    lines += [f"ExecStart={' '.join(map(_quote, [python, '-m', 'spinalatlas', *s.args]))}",
              "Restart=on-failure", "RestartSec=5", "KillMode=mixed", "TimeoutStopSec=60", "", "[Install]",
              f"WantedBy={'multi-user.target' if s.scope == 'system' else 'default.target'}", ""]
    return "\n".join(lines)


def _unit_path(s: Service) -> Path:
    return (Path("/etc/systemd/system") if s.scope == "system" else Path.home() / ".config" / "systemd" / "user") / f"{s.name}.service"


def _ctl(s: Service, *args: str, check: bool = True):
    return _run("systemctl", *(["--user"] if s.scope == "user" else []), *args, check=check)


def linger() -> bool:
    r = _run("loginctl", "show-user", getpass.getuser(), "-p", "Linger", check=False)
    return "Linger=yes" in r.stdout


# --- Windows ---
def _owner() -> tuple[str, str, str]:
    return (os.getenv("SPINALATLAS_INSTALL_ID", ""), os.getenv("SPINALATLAS_INSTALL_SCOPE", ""),
            os.getenv("SPINALATLAS_LAUNCHER", ""))


def check_owner(s: Service) -> None:
    if sys.platform != "win32":
        return
    identity, scope, launcher = _owner()
    if (s.install_id, s.install_scope, os.path.normcase(s.launcher)) != (identity, scope, os.path.normcase(launcher)):
        raise ServiceError(f"служба {s.name} принадлежит другой установке или создана прежней версией. Укажите другое имя: --name")


def task_xml(s: Service, python: str = sys.executable) -> str:
    """Задание планировщика. Для себя — при входе в Windows, для всех (scope=system) — при включении компьютера."""
    pythonw = Path(python).with_name("pythonw.exe")
    exe, args = str(pythonw if pythonw.exists() else python), ["-m", "spinalatlas", *s.args]
    identity, scope, launcher = _owner()
    description = f"SpinalAtlas:{scope}:{identity}" if identity else "SpinalAtlas"
    if launcher:  # папка Python сменится при обновлении, launcher.exe останется
        exe, args = launcher, ["run", *s.args]
    user = f"{os.environ.get('USERDOMAIN', '')}\\{getpass.getuser()}".lstrip("\\")
    trigger = "<BootTrigger><Enabled>true</Enabled></BootTrigger>" if s.scope == "system" else f"<LogonTrigger><Enabled>true</Enabled><UserId>{escape(user)}</UserId></LogonTrigger>"
    return f"""<?xml version="1.0" encoding="UTF-16"?>
<Task version="1.2" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
  <RegistrationInfo><Description>{escape(description)}</Description></RegistrationInfo>
  <Triggers>{trigger}</Triggers>
  <Principals><Principal id="Author"><UserId>{escape(user)}</UserId><LogonType>{'S4U' if s.scope == 'system' else 'InteractiveToken'}</LogonType><RunLevel>LeastPrivilege</RunLevel></Principal></Principals>
  <Settings><MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy><DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries><StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>
    <ExecutionTimeLimit>PT0S</ExecutionTimeLimit><RestartOnFailure><Interval>PT1M</Interval><Count>10</Count></RestartOnFailure><Priority>6</Priority></Settings>
  <Actions Context="Author"><Exec><Command>{escape(exe)}</Command><Arguments>{escape(subprocess.list2cmdline(args))}</Arguments><WorkingDirectory>{escape(s.folder)}</WorkingDirectory></Exec></Actions>
</Task>
"""


def _task(s: Service) -> str:
    return f"SpinalAtlas\\{s.name}"


# --- общее ---
def preview(s: Service) -> str:
    return task_xml(s) if sys.platform == "win32" else unit_text(s)


def install(s: Service) -> list[str]:
    """Ставит и запускает службу. Возвращает замечания для пользователя."""
    check_name(s.name)
    notes = []
    old = None
    if (_records() / f"{s.name}.json").is_file():
        old = load(s.name)
        check_owner(old)
        if (old.role, old.scope, os.path.normcase(old.folder)) != (s.role, s.scope, os.path.normcase(s.folder)):
            raise ServiceError(f"служба {s.name} уже занята: {old.folder}. Удалите её или задайте другое имя: --name")
    if sys.platform == "win32":
        import tempfile
        s.install_id, s.install_scope, s.launcher = _owner()
        with tempfile.TemporaryDirectory() as t:
            f = Path(t) / "task.xml"
            f.write_text(task_xml(s), encoding="utf-16")
            try:
                # У другой копии может быть отдельная папка настроек и задание с тем же именем.
                _run("schtasks", "/Create", "/TN", _task(s), "/XML", str(f), *(["/F"] if old else []))
            except ServiceError as e:
                raise ServiceError(f"{e}. Для запуска при включении компьютера нужны права администратора" if s.scope == "system" else str(e)) from e
    else:
        if shutil.which("systemctl") is None:
            raise ServiceError("нет systemctl: запускайте «spinalatlas up» своим способом")
        p = _unit_path(s)
        if old is None and p.exists():
            raise ServiceError(f"файл {p} создан не этой программой, задайте другое имя: --name")
        try:
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(unit_text(s), encoding="utf-8")
        except PermissionError as e:
            raise ServiceError(f"нет прав на {p}: запустите через sudo") from e
        _ctl(s, "daemon-reload")
        _ctl(s, "enable", s.name)
        if s.scope == "user" and not linger():
            notes.append("после перезагрузки служба запустится только при входе пользователя. Чтобы запускалась сразу: loginctl enable-linger")
    _records().mkdir(parents=True, exist_ok=True)
    (_records() / f"{s.name}.json").write_text(json.dumps(asdict(s), ensure_ascii=False, indent=1), encoding="utf-8")
    restart(s)
    return notes


def start(s: Service) -> None:
    check_owner(s)
    _run("schtasks", "/Run", "/TN", _task(s)) if sys.platform == "win32" else _ctl(s, "start", s.name)


def stop(s: Service) -> None:
    check_owner(s)
    if sys.platform != "win32":
        _ctl(s, "stop", s.name)
        return
    from .launch import down
    if s.role != "system" or not down(Path(s.folder)):
        _run("schtasks", "/End", "/TN", _task(s), check=False)


def restart(s: Service) -> None:
    if sys.platform == "win32":
        stop(s)
        start(s)
    else:
        _ctl(s, "restart", s.name)


def active(s: Service) -> bool:
    if sys.platform == "win32":
        if s.role == "system":
            from .launch import running
            return running(Path(s.folder))
        r = _run("powershell", "-NoProfile", "-Command", f"(Get-ScheduledTask -TaskPath '\\SpinalAtlas\\' -TaskName '{s.name}').State", check=False)
        return r.stdout.strip() == "Running"
    return _ctl(s, "is-active", s.name, check=False).stdout == "active"


def uninstall(s: Service) -> None:
    """Убирает автозапуск. Рабочее пространство не трогает."""
    if sys.platform == "win32":
        stop(s)
        _run("schtasks", "/Delete", "/TN", _task(s), "/F")
    else:
        _ctl(s, "disable", "--now", s.name, check=False)
        _unit_path(s).unlink(missing_ok=True)
        _ctl(s, "daemon-reload", check=False)
    if s.env_file:
        Path(s.env_file).unlink(missing_ok=True)
    (_records() / f"{s.name}.json").unlink(missing_ok=True)


def worker_env(name: str, token: str) -> Path:
    """Токен вычислителя хранится отдельным файлом, который читает только владелец: в списке процессов его не видно."""
    folder = _records()
    if (folder / f"{check_name(name)}.json").is_file():
        check_owner(load(name))
    folder.mkdir(parents=True, exist_ok=True)
    p = folder / f"{check_name(name)}.env"
    fd = os.open(p, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(f"SPINALATLAS_WORKER_TOKEN={token}\n")
    from ..orchestrator.secrets import restrict_file
    restrict_file(p)
    return p
