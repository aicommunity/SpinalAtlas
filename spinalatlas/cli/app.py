"""Разбор командной строки. Тяжёлые модули загружаются внутри команд, чтобы справка открывалась сразу."""
from __future__ import annotations

from pathlib import Path
from typing import Optional

import typer

from .. import __version__

app = typer.Typer(no_args_is_help=True, add_completion=True, pretty_exceptions_show_locals=False,
                  help="SpinalAtlas: атлас и картирование срезов спинного мозга.")
desktop = typer.Typer(no_args_is_help=True, help="Окна правки napari (нужна установка spinalatlas[desktop]).")
app.add_typer(desktop, name="desktop")


def _version(value: bool) -> None:
    if value:
        typer.echo(f"spinalatlas {__version__}")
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
    r = pipeline.run_config(io.load_config(config))
    typer.echo(f"{r['text']}\nотчёт: {r['report']}")


@app.command("eval")
def evaluate(name: Optional[str] = typer.Argument(None, help="Имя проверки. Без имени — список.")) -> None:
    """Запустить проверку качества здесь же, без очереди."""
    from ..core import evals
    if name is None:
        typer.echo(evals.table([(k, c.title, "готова" if evals.available(k) else f"нужно: {c.needs}") for k, c in evals.CHECKS.items()], ("имя", "проверка", "состояние")))
        return
    if name not in evals.CHECKS:
        raise typer.BadParameter(f"нет такой проверки: {name}")
    if not evals.available(name):
        raise typer.BadParameter(f"нет настройки configs/{name}.yaml; нужно: {evals.CHECKS[name].needs}")
    r = evals.run_check(name)
    typer.echo(evals.text(r))
    raise typer.Exit(int(r["failed"] > 0))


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
