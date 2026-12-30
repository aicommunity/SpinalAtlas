"""Разбор командной строки. Тяжёлые модули загружаются внутри команд, чтобы справка открывалась сразу."""
from __future__ import annotations

from pathlib import Path
from typing import Optional

import typer

from .. import __version__
from .._build import build

app = typer.Typer(no_args_is_help=True, add_completion=True, pretty_exceptions_show_locals=False,
                  help="SpinalAtlas: атлас и картирование срезов спинного мозга.")
desktop = typer.Typer(no_args_is_help=True, help="Окна правки napari (нужна установка spinalatlas[desktop]).")
app.add_typer(desktop, name="desktop")


def _version(value: bool) -> None:
    if value:
        typer.echo(f"spinalatlas {__version__}" + (f", сборка {build()}" if build() else ""))
        raise typer.Exit()


@app.callback()
def common(workspace: Optional[Path] = typer.Option(None, "--workspace", "-w", help="Рабочее пространство. По умолчанию SPINALATLAS_HOME или папка с spinalatlas.json."),
           version: bool = typer.Option(False, "--version", callback=_version, is_eager=True, help="Показать версию.")) -> None:
    if workspace:
        import os

        from ..core.paths import ENV
        os.environ[ENV] = str(workspace.expanduser().resolve())


@app.command("init")
def init(path: Optional[Path] = typer.Argument(None, help="Папка. По умолчанию — текущее рабочее пространство.")) -> None:
    """Создать рабочее пространство."""
    from ..core.paths import init_workspace
    typer.echo(f"рабочее пространство: {init_workspace(path)}")


@app.command("run")
def run(config: str = typer.Argument(..., help="Имя настройки из configs или путь к файлу YAML.")) -> None:
    """Обработать срез здесь же, без очереди, и построить отчёт."""
    from ..core import io, pipeline
    cfg = io.load_config(config)
    cfg.setdefault("specimen", {"species": cfg.get("species", "")})
    r = pipeline.run_config(cfg)
    typer.echo(f"{r['text']}\nотчёт: {r['report']}")


@app.command("eval")
def evaluate(name: Optional[str] = typer.Argument(None, help="Имя проверки. Без имени — список."),
             edited_atlas: bool = typer.Option(False, "--edited-atlas", help="Оценить собственные правки атласа в проверках register и assign.")) -> None:
    """Запустить проверку качества здесь же, без очереди."""
    from ..core import evals
    if name is None:
        typer.echo(evals.table([(k, c.title, "готова" if evals.available(k) else f"нужно: {c.needs}") for k, c in evals.CHECKS.items()], ("имя", "проверка", "состояние")))
        return
    if name not in evals.CHECKS:
        raise typer.BadParameter(f"нет такой проверки: {name}")
    if edited_atlas and name not in evals.EDITABLE:
        raise typer.BadParameter("--edited-atlas применим только к проверкам register и assign")
    if not evals.available(name):
        raise typer.BadParameter(f"нет настройки configs/{name}.yaml; нужно: {evals.CHECKS[name].needs}")
    r = evals.run_check(name, edited_atlas=edited_atlas)
    typer.echo(evals.text(r))
    raise typer.Exit(int(r["failed"] > 0))


# --- запуск системы ---
def _settings(**kw):
    from pydantic import ValidationError

    from ..core.paths import init_workspace
    from ..service import settings
    ws = init_workspace()
    try:
        return ws, settings.load(ws, **kw)
    except (ValidationError, ValueError) as e:
        raise typer.BadParameter(f"настройки сервера: {e}") from e


HOST = typer.Option(None, help="Адрес веб-интерфейса. 0.0.0.0 — доступ из сети, тогда нужен вход.")
PORT = typer.Option(None, help="Порт веб-интерфейса, обычно 8420.")


@app.command("up")
def up(host: Optional[str] = HOST, port: Optional[int] = PORT, browser: bool = typer.Option(False, "--open", help="Открыть интерфейс в браузере, когда система запустится."),
       without_worker: bool = typer.Option(False, "--without-worker", help="Не запускать вычислитель: считать будут другие машины.")) -> None:
    """Запустить всю систему: управление, оркестратор и вычислитель."""
    from ..service.lock import Busy
    from ..service.supervisor import PARTS, Supervisor
    ws, s = _settings(host=host, port=port)

    def ready(ok: bool) -> None:
        typer.echo(f"SpinalAtlas работает: {s.url}" if ok else "система не ответила за минуту, смотрите журналы в state/logs")
        if ok and s.auth_required and (ws / "state" / "first-login.txt").exists():
            typer.echo(f"имя и пароль для первого входа: {ws / 'state' / 'first-login.txt'}")
        if ok and browser:
            import webbrowser
            webbrowser.open(s.url)
    typer.echo(f"рабочее пространство: {ws}\nостановить: Ctrl+C")
    options = [*(["--host", host] if host else []), *(["--port", str(port)] if port else [])]
    try:
        Supervisor(ws, s, PARTS[:2] if without_worker else PARTS, options).run(ready)
    except Busy:
        typer.echo("система уже запущена в этом рабочем пространстве", err=True)
        raise typer.Exit(1) from None


@app.command("down")
def down() -> None:
    """Остановить систему, запущенную в этом рабочем пространстве."""
    from ..core.paths import workspace
    from ..service import launch
    ws = workspace()
    if not launch.running(ws):
        typer.echo("система не запущена")
        return
    if not launch.down(ws):
        typer.echo("система не остановилась за 45 секунд, журналы в state/logs", err=True)
        raise typer.Exit(1)
    typer.echo("система остановлена")


@app.command("launch", hidden=True)
def launch_command(role: str = typer.Argument(..., help="full или client.")) -> None:
    """Запуск для значка в трее Windows."""
    from ..core.paths import init_workspace
    from ..service import launch
    launch.client() if role == "client" else launch.full(init_workspace())


@app.command("part", hidden=True)
def part(name: str, host: Optional[str] = None, port: Optional[int] = None) -> None:
    """Одна часть системы. Запускается надзирателем."""
    from ..service import parts
    ws, s = _settings(host=host, port=port)
    {"orchestrator": parts.orchestrator, "server": parts.server, "worker": parts.worker}[name](ws, s)


@app.command("worker")
def worker(server: str = typer.Option(..., "--server", help="Адрес сервера, для которого считать, например http://сервер:8420."),
           token: Optional[str] = typer.Option(None, envvar="SPINALATLAS_WORKER_TOKEN", help="Токен вычислителя: выдаётся в разделе «Вычислители»."),
           token_file: Optional[Path] = typer.Option(None, "--token-file", exists=True, dir_okay=False, help="Файл со строкой SPINALATLAS_WORKER_TOKEN=…"),
           name: Optional[str] = typer.Option(None, help="Как показывать эту машину в списке."),
           cpu_slots: int = typer.Option(1, min=0, help="Сколько обычных задач считать сразу."),
           nets: bool = typer.Option(True, help="Брать задачи с нейросетями."),
           insecure: bool = typer.Option(False, "--insecure", help="Не проверять сертификат HTTPS.")) -> None:
    """Считать задачи другого сервера на этой машине."""
    from ..client.connections import normal_url
    from ..service import parts
    from ..service.lock import Busy
    if token_file:
        token = token_file.read_text(encoding="utf-8").strip().rpartition("=")[2]
    if not token:
        raise typer.BadParameter("нужен токен: --token или --token-file")
    from ..service.settings import Settings
    try:
        parts.worker(None, Settings(cpu_slots=cpu_slots, nets=nets), normal_url(server), token, name, not insecure)
    except Busy:
        typer.echo("вычислитель на этой машине уже запущен", err=True)
        raise typer.Exit(1) from None


@app.command("client")
def client(server: Optional[str] = typer.Option(None, "--server", help="Адрес сервера. Можно добавить и потом, в интерфейсе."),
           user: Optional[str] = typer.Option(None, help="Имя на сервере; пароль будет запрошен."),
           port: int = typer.Option(8430, help="Порт локального интерфейса."), browser: bool = typer.Option(True, "--open/--no-open", help="Открыть браузер.")) -> None:
    """Интерфейс и курс на этой машине, расчёты и данные — на выбранном сервере."""
    if server:
        _connect(server, None, user, True)
    from ..client.app import create_app
    from ..service import parts
    typer.echo(f"SpinalAtlas, клиент: http://127.0.0.1:{port}\nостановить: Ctrl+C")
    if browser:
        import threading
        import time
        import webbrowser

        import httpx

        def _open_when_ready() -> None:
            url = f"http://127.0.0.1:{port}"
            deadline = time.monotonic() + 15.0
            while time.monotonic() < deadline:
                try:
                    if httpx.get(f"{url}/api/v1/health", timeout=1.0).status_code == 200:
                        webbrowser.open(url)
                        return
                except httpx.HTTPError:
                    pass
                time.sleep(0.2)

        threading.Thread(target=_open_when_ready, daemon=True).start()
    parts.serve(create_app(port), "127.0.0.1", port)


# --- автозапуск ---
service_app = typer.Typer(no_args_is_help=True, help="Автозапуск: служба systemd в Linux, задание планировщика в Windows.")
app.add_typer(service_app, name="service")
NAME = typer.Option("spinalatlas", "--name", help="Имя службы. Своё имя нужно, если копий несколько.")


def _service(action):
    from ..service.manager import ServiceError
    try:
        return action()
    except ServiceError as e:
        typer.echo(str(e), err=True)
        raise typer.Exit(1) from None


@service_app.command("install")
def service_install(name: str = NAME, host: Optional[str] = HOST, port: Optional[int] = PORT,
                    worker_for: Optional[str] = typer.Option(None, "--worker-for", help="Поставить не систему, а вычислитель для этого сервера."),
                    token: Optional[str] = typer.Option(None, envvar="SPINALATLAS_WORKER_TOKEN", help="Токен вычислителя."),
                    cpu_slots: int = typer.Option(1, min=0, help="Для вычислителя: сколько обычных задач считать сразу."),
                    system: bool = typer.Option(False, "--system", help="Запускать при включении компьютера. Нужны права администратора."),
                    account: Optional[str] = typer.Option(None, "--account", help="Linux, вместе с --system: от чьего имени работать."),
                    show: bool = typer.Option(False, "--show", help="Только показать описание службы, ничего не менять.")) -> None:
    """Запускать SpinalAtlas автоматически."""
    import sys

    from ..service import manager, settings
    scope = "system" if system else "user"
    if not show:
        for existing in manager.installed():
            if existing.name == name:
                _service(lambda s=existing: manager.check_owner(s))
                if existing.scope != scope or existing.role != ("worker" if worker_for else "system"):
                    raise typer.BadParameter(f"служба {name} уже занята. Укажите другое имя: --name")
    if system and sys.platform != "win32" and not account and not show:
        raise typer.BadParameter("укажите --account: от чьего имени работать службе")
    if worker_for:
        from platformdirs import user_data_path

        from ..client.connections import normal_url
        if not token and not show:
            token = typer.prompt("токен вычислителя", hide_input=True)
        if system and sys.platform != "win32" and account:
            import pwd
            try:
                pw = pwd.getpwnam(account)
                folder = Path(pw.pw_dir) / ".local" / "share" / "SpinalAtlas"
            except KeyError as e:
                if not show:
                    raise typer.BadParameter(f"нет системного пользователя {account}") from e
                folder = Path("/home") / account / ".local" / "share" / "SpinalAtlas"
        else:
            folder = user_data_path("SpinalAtlas", appauthor=False)
        if not show:
            folder.mkdir(parents=True, exist_ok=True)
        env = "" if show else str(_service(lambda: manager.worker_env(name, token)))
        args = ["worker", "--server", normal_url(worker_for), "--cpu-slots", str(cpu_slots), *(["--token-file", env] if env and sys.platform == "win32" else [])]
        s = manager.Service(name, "worker", str(folder), args, scope, account or "", env)
    else:
        ws, cfg = _settings(host=host, port=port)
        if (host or port) and not show:
            settings.save(ws, cfg)
        s = manager.Service(name, "system", str(ws), ["-w", str(ws), "up"], scope, account or "")
    if show:
        typer.echo(manager.preview(s))
        return
    for note in _service(lambda: manager.install(s)):
        typer.echo("внимание: " + note)
    typer.echo(f"служба {name} установлена и запускается" + ("" if worker_for else f": {cfg.url}"))


@service_app.command("uninstall")
def service_uninstall(name: str = NAME, if_installed: bool = typer.Option(False, "--if-installed", hidden=True)) -> None:
    """Остановить и убрать автозапуск. Данные остаются."""
    from ..service import manager
    if if_installed and name not in [s.name for s in manager.installed()]:
        return
    _service(lambda: manager.uninstall(manager.load(name)))
    typer.echo(f"служба {name} удалена, данные сохранены")


@service_app.command("start")
def service_start(name: str = NAME, if_installed: bool = typer.Option(False, "--if-installed", hidden=True)) -> None:
    """Запустить."""
    from ..service import manager
    if if_installed and name not in [s.name for s in manager.installed()]:
        return
    _service(lambda: manager.start(manager.load(name)))


@service_app.command("stop")
def service_stop(name: str = NAME) -> None:
    """Остановить."""
    from ..service import manager
    _service(lambda: manager.stop(manager.load(name)))


@service_app.command("restart")
def service_restart(name: str = NAME) -> None:
    """Перезапустить, например после обновления."""
    from ..service import manager
    _service(lambda: manager.restart(manager.load(name)))


@service_app.command("status")
def service_status() -> None:
    """Показать установленные службы."""
    from ..service import manager
    _table([(s.name, "система" if s.role == "system" else "вычислитель", "работает" if _service(lambda s=s: manager.active(s)) else "остановлена", s.folder) for s in manager.installed()],
           ("служба", "роль", "состояние", "папка"))


# --- подключения ---
connections_app = typer.Typer(no_args_is_help=True, help="Серверы, к которым подключается эта машина.")
app.add_typer(connections_app, name="connection")


def _connect(url: str, name: Optional[str], user: Optional[str], verify: bool) -> None:
    from ..client import connections
    try:
        need = connections.probe(connections.normal_url(url), verify)["auth_required"]
        if need and not user:
            user = typer.prompt("имя")
        password = typer.prompt("пароль", hide_input=True) if need else None
        c = connections.add(url, name, user, password, verify)
    except connections.ConnectError as e:
        typer.echo(str(e), err=True)
        raise typer.Exit(1) from None
    typer.echo(f"подключено: {c['name']} ({c['url']})")


@connections_app.command("add")
def connection_add(url: str, name: Optional[str] = None, user: Optional[str] = None, insecure: bool = typer.Option(False, "--insecure", help="Не проверять сертификат HTTPS.")) -> None:
    """Добавить сервер и выбрать его."""
    _connect(url, name, user, not insecure)


@connections_app.command("find")
def connection_find() -> None:
    """Найти серверы SpinalAtlas в этой сети."""
    from ..service import discovery
    found = discovery.find()
    for s in found:
        typer.echo(f"{s['name']}  {s['url']}  {s['version']}")
    if not found:
        typer.echo("никто не ответил: на сервере должен быть открыт доступ из сети и порт поиска UDP " + str(discovery.PORT))


@connections_app.command("list")
def connection_list() -> None:
    """Показать подключения."""
    from ..client import connections
    d = connections.load()
    for s in d["servers"]:
        typer.echo(f"{'*' if s['name'] == d['current'] else ' '} {s['name']}  {s['url']}  {s['user'] or 'без входа'}")
    if not d["servers"]:
        typer.echo("подключений нет")


@connections_app.command("use")
def connection_use(name: str) -> None:
    """Выбрать сервер."""
    from ..client import connections
    connections.select(name)


@connections_app.command("remove")
def connection_remove(name: str) -> None:
    """Удалить подключение и отозвать его токен."""
    from ..client import connections
    connections.remove(name)


# --- работа с сервером ---
SERVER = typer.Option(None, "--server", "-s", help="Имя подключения или адрес. По умолчанию — сервер этого рабочего пространства.")
STATES = {"waiting": "ждёт", "queued": "в очереди", "running": "идёт", "done": "готова", "failed": "ошибка", "cancelled": "отменена"}


def _api(server: Optional[str]):
    from ..client.api import connect
    return connect(server)


def _table(rows, head) -> None:
    from ..core.evals import table
    typer.echo(table(rows, head) if rows else "пусто")


def _follow(s, jobs: list[dict]) -> int:
    """Показывает ход связанных задач до конца."""
    bad = 0
    for j in jobs:
        typer.echo(f"{j['title']} ({j['id']})")
        last = [""]

        def show(q, last=last):
            line = f"  {STATES[q['state']]} {q['progress']:.0%} {q['stage']}"
            if line != last[0]:
                typer.echo(line)
                last[0] = line
        q = s.wait(j["id"], show)
        if q["state"] != "done":
            typer.echo(f"  {q['error']}", err=True)
            bad = 1
        elif (q["result"] or {}).get("text"):
            typer.echo("  " + q["result"]["text"].replace("\n", "\n  "))
    return bad


@app.command("status")
def status(server: Optional[str] = SERVER) -> None:
    """Состояние системы, очереди и вычислителей."""
    with _api(server) as s:
        d = s.get("/status")
        typer.echo(f"SpinalAtlas {d['version']} на {s.url}\nрабочее пространство: {d['workspace']}, свободно {d['disk_free'] / 1e9:.0f} ГБ, срезов: {d['sections']}")
        if d["queue"] is None:
            typer.echo(d["queue_error"], err=True)
            raise typer.Exit(1)
        typer.echo("задачи: " + (", ".join(f"{STATES[k]} {v}" for k, v in d["queue"]["counts"].items()) or "нет"))
        _table([(w["name"], "на связи" if w["online"] else "нет связи", "другая машина" if w["remote"] else "эта машина", w["info"].get("gpu") or "—", len(w["jobs"])) for w in d["queue"]["workers"]],
               ("вычислитель", "состояние", "где", "видеокарта", "задач"))


project_app = typer.Typer(no_args_is_help=True, help="Проекты: срезы одного животного.")
app.add_typer(project_app, name="project")


@project_app.command("list")
def project_list(server: Optional[str] = SERVER) -> None:
    """Показать проекты."""
    with _api(server) as s:
        _table([(p["id"], p["name"], p["animal"] or "?", p["group"] or "—", p["counts"]["sections"], p["counts"]["computed"]) for p in s.get("/projects")], ("id", "название", "животное", "группа", "срезов", "рассчитано"))


@project_app.command("add")
def project_add(name: str, animal: str = "", species: str = typer.Option("", help="Вид животного: кошка, крыса…"), age: str = typer.Option("", help="Возраст: adult — взрослое, young — детёныш (у кошки примерно до полугода), unknown — неизвестен."),
                group: str = typer.Option("", help="Группа для сравнения животных, например «контроль»."), note: str = "", server: Optional[str] = SERVER) -> None:
    """Создать проект."""
    with _api(server) as s:
        typer.echo(f"проект {s.post('/projects', {'name': name, 'animal': animal, 'species': species, 'age_group': age, 'group': group, 'note': note})['id']}")


@project_app.command("export")
def project_export(projects: list[str] = typer.Argument(None, help="Номера проектов из «project list»."), out: Path = typer.Option(..., "--out", "-o", help="Файл .zip."), atlas: bool = typer.Option(False, "--atlas", help="Добавить свои правки атласа."),
                   all_runs: bool = typer.Option(False, "--all-runs", help="Все расчёты, а не только принятые и последние."), about: str = typer.Option("", help="Пояснение для того, кто загрузит архив."), server: Optional[str] = SERVER) -> None:
    """Выгрузить проекты одним архивом для другой установки."""
    with _api(server) as s:
        s.export(projects or [], out, atlas, "all" if all_runs else "last", about)
        typer.echo(f"{out}: {out.stat().st_size / 1e6:.1f} МБ")


@project_app.command("import")
def project_import(archive: Path = typer.Argument(..., exists=True, dir_okay=False), server: Optional[str] = SERVER,
                   preview: bool = typer.Option(False, "--preview", help="Проверить и вывести JSON без загрузки в коллекцию."),
                   inspect: Optional[str] = typer.Option(None, "--inspect", help="Сравнить две правки по ключу из предварительной проверки."),
                   resolutions: Optional[Path] = typer.Option(None, "--resolutions", exists=True, dir_okay=False, help="JSON с выбором current или incoming для каждого ключа.")) -> None:
    """Проверить архив или загрузить его с явным выбором параллельных правок."""
    import json
    choices = None
    if resolutions:
        if preview or inspect:
            raise typer.BadParameter("для проверки не нужны решения о загрузке")
        try:
            choices = json.loads(resolutions.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError) as e:
            raise typer.BadParameter("не удалось прочесть JSON решений") from e
        if not isinstance(choices, dict) or not choices or any(v not in ("current", "incoming") for v in choices.values()):
            raise typer.BadParameter("в JSON укажите для каждого ключа current или incoming")
    with _api(server) as s:
        if preview or inspect:
            typer.echo(json.dumps(s.load(archive, preview=True, inspect=inspect), ensure_ascii=False, indent=2))
            return
        r = s.load(archive, resolutions=choices)
        for p in r["projects"]:
            typer.echo(f"проект {p['id']}: {p['name']}{'' if p['state'] == 'new' else ' (уже был)'}")
        new = sum(q["state"] == "new" for q in r["sections"])
        typer.echo(f"срезов: новых {new}, известных {len(r['sections']) - new}; расчётов: {r['jobs']}; правок атласа: {sum(q['state'] == 'taken' for q in r['atlas'])}")
        for n in r["notes"]:
            typer.echo(n, err=True)


section_app = typer.Typer(no_args_is_help=True, help="Срезы.")
app.add_typer(section_app, name="section")


@section_app.command("list")
def section_list(project: str = typer.Option("", "--project", "-p", help="Только срезы этого проекта."), server: Optional[str] = SERVER) -> None:
    """Показать срезы."""
    with _api(server) as s:
        rows = [d for d in s.get("/sections") if not project or d["project"] == project]
        _table([(d["id"], d["name"], d["project"], d["stain"] or "?", d["animal"] or "?", f"{d['width']}×{d['height']}") for d in rows], ("id", "название", "проект", "окраска", "животное", "размер"))


@section_app.command("add")
def section_add(file: Path = typer.Argument(..., exists=True, dir_okay=False), name: Optional[str] = None,
                stain: str = typer.Option("", help="myelin, neun, other или пусто, если неизвестна."), animal: str = "", um_per_px: Optional[float] = None,
                turns: int = typer.Option(0, min=0, max=3, help="Повороты на 90° против часовой стрелки, чтобы дорсальная сторона была сверху."),
                note: str = "", project: str = typer.Option("", "--project", "-p", help="Проект. Без него срез попадёт в проект животного --animal."), server: Optional[str] = SERVER) -> None:
    """Загрузить снимок."""
    with _api(server) as s:
        d = s.add_section(file, name=name or file.stem, stain=stain, animal=animal, um_per_px=um_per_px, quarter_turns=turns, note=note, project=project)
        typer.echo(f"срез {d['id']}: {d['name']}, {d['width']}×{d['height']}, проект {d['project']}")


@section_app.command("process")
def section_process(section: str, pipeline: str = typer.Option(..., "--pipeline", "-p", help="myelin или neurons."),
                    wait: bool = typer.Option(False, "--wait", help="Дождаться конца."), server: Optional[str] = SERVER) -> None:
    """Поставить обработку среза в очередь."""
    with _api(server) as s:
        jobs = s.process(section, pipeline)
        if wait:
            raise typer.Exit(_follow(s, jobs))
        for j in jobs:
            typer.echo(f"{j['id']}  {j['title']}: {STATES[j['state']]}")


job_app = typer.Typer(no_args_is_help=True, help="Очередь задач.")
app.add_typer(job_app, name="job")


@job_app.command("submit")
def job_submit(type: str, param: Optional[list[str]] = typer.Option(None, "--param", "-P", help="имя=значение; значение читается как JSON, иначе как текст."),
               title: Optional[str] = None, wait: bool = typer.Option(False, "--wait", help="Дождаться конца."), server: Optional[str] = SERVER) -> None:
    """Поставить задачу любого типа."""
    import json
    params = {}
    for p in param or []:
        k, eq, v = p.partition("=")
        if not eq:
            raise typer.BadParameter(f"нужно имя=значение: {p}")
        try:
            params[k] = json.loads(v)
        except ValueError:
            params[k] = v
    with _api(server) as s:
        j = s.submit(type, title, **params)
        if wait:
            raise typer.Exit(_follow(s, [j]))
        typer.echo(j["id"])


@job_app.command("types")
def job_types(server: Optional[str] = SERVER) -> None:
    """Какие бывают задачи."""
    with _api(server) as s:
        _table([(t["name"], t["title"], ", ".join(t["needs"]) or "—") for t in s.get("/tasks")], ("тип", "название", "нужно"))


@job_app.command("list")
def job_list(limit: int = 20, server: Optional[str] = SERVER) -> None:
    """Последние задачи."""
    with _api(server) as s:
        _table([(j["id"], STATES[j["state"]], f"{j['progress']:.0%}", j["title"], j["worker_name"] or "—", j["created_by"]) for j in s.get("/jobs", limit=limit)],
               ("id", "состояние", "ход", "задача", "вычислитель", "поставил"))


@job_app.command("logs")
def job_logs(job: str, follow: bool = typer.Option(False, "--follow", "-f", help="Ждать новых строк."), server: Optional[str] = SERVER) -> None:
    """Журнал задачи."""
    import time
    with _api(server) as s:
        offset = 0
        while True:
            d = s.get(f"/jobs/{job}/log", offset=offset)
            typer.echo(d["text"], nl=False)
            if not follow or (d["final"] and d["offset"] == offset):
                return
            offset = d["offset"]
            time.sleep(0.5)


@job_app.command("cancel")
def job_cancel(job: str, server: Optional[str] = SERVER) -> None:
    """Остановить задачу."""
    with _api(server) as s:
        typer.echo(STATES[s.post(f"/jobs/{job}/cancel")["state"]])


@job_app.command("retry")
def job_retry(job: str, server: Optional[str] = SERVER) -> None:
    """Повторить неудавшуюся задачу."""
    with _api(server) as s:
        typer.echo(STATES[s.post(f"/jobs/{job}/retry")["state"]])


@job_app.command("repeat")
def job_repeat(job: str, wait: bool = typer.Option(False, "--wait", help="Дождаться и сравнить с исходным расчётом."), server: Optional[str] = SERVER) -> None:
    """Повторить готовый расчёт с теми же входами, какими они были тогда."""
    with _api(server) as s:
        j = s.post(f"/jobs/{job}/repeat")
        if not wait:
            typer.echo(j["id"])
            return
        if _follow(s, [j]):
            raise typer.Exit(1)
        r = s.get(f"/jobs/{j['id']}/inputs")["repeat"]
        typer.echo("совпал полностью" if r["same"] else "числа совпали, отличаются файлы: " + ", ".join(r["files"]) if r["numbers"] else "не совпал")
        raise typer.Exit(0 if r["numbers"] else 1)


@job_app.command("download")
def job_download(job: str, folder: Path = typer.Argument(..., help="Куда сохранить файлы результата."), server: Optional[str] = SERVER) -> None:
    """Скачать результат."""
    with _api(server) as s:
        typer.echo(f"файлов: {len(s.download(job, folder))}, папка {folder}")


@app.command("check")
def check(name: Optional[str] = typer.Argument(None, help="Имя проверки. Без имени — список с последними результатами."), server: Optional[str] = SERVER) -> None:
    """Проверки качества через очередь."""
    with _api(server) as s:
        if name:
            raise typer.Exit(_follow(s, [s.post(f"/checks/{name}")]))
        rows = [(c["name"], c["title"], "нужно: " + c["needs"] if not c["ready"] else "не запускалась" if not c["last"] else f"не выполнено {c['last']['failed']} из {c['last']['limits']}") for c in s.get("/checks")]
        _table(rows, ("имя", "проверка", "критерии"))


user_app = typer.Typer(no_args_is_help=True, help="Учётные записи сервера.")
app.add_typer(user_app, name="user")


@user_app.command("list")
def user_list(server: Optional[str] = SERVER) -> None:
    """Показать пользователей."""
    with _api(server) as s:
        _table([(u["name"], u["role"], "отключён" if u["disabled"] else "действует") for u in s.get("/users")], ("имя", "роль", "состояние"))


@user_app.command("add")
def user_add(name: str, role: str = typer.Option("researcher", help="observer, researcher или admin."), server: Optional[str] = SERVER) -> None:
    """Добавить пользователя. Временный пароль покажется один раз."""
    import secrets
    password = secrets.token_urlsafe(9)
    with _api(server) as s:
        s.post("/users", {"name": name, "role": role, "password": password})
    typer.echo(f"{name}: временный пароль {password}\nпри первом входе его попросят сменить")


@app.command("doctor")
def doctor() -> None:
    """Проверить установку: пакеты, видеокарту, веса сетей и рабочее пространство."""
    import sys

    from ..core import atlas, regions
    from ..core.paths import MARKER, workspace
    from ..worker.agent import capabilities, gpu_info
    ws = workspace()
    caps, info = capabilities()
    if caps:
        info |= gpu_info()
    n = sum(bool(regions.load(i)) for i in atlas.load())
    for k, v in (("SpinalAtlas", f"{__version__}, сборка {build() or 'неизвестна'}"), ("Python", sys.version.split()[0]), ("рабочее пространство", f"{ws}{'' if (ws / MARKER).exists() else ' (ещё не создано: spinalatlas init)'}"),
                 ("атлас", f"{n} из 84 позиций"), ("нейросети", info["nets"]), ("видеокарта", info.get("gpu") or "не используется")):
        typer.echo(f"{k}: {v}")
    if n != 84:
        raise typer.Exit(1)


@desktop.command("edit")
def desktop_edit(position: str = typer.Argument(..., help="Позиция атласа, например L4_M.")) -> None:
    """Правка границ пластин."""
    from ..desktop import edit
    edit.open_window(position)


@desktop.command("points")
def desktop_points(tile: str = typer.Argument(..., help="Фрагмент, например D1.")) -> None:
    """Правка разметки нейронов."""
    from ..desktop import points
    points.open_window(tile)
