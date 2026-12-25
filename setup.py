"""Добавляет в пакет build.json: из какого коммита он собран. Всё остальное описано в pyproject.toml."""
import importlib.util
import json
from pathlib import Path

from setuptools import setup
from setuptools.command.build_py import build_py
from setuptools.command.sdist import sdist

ROOT = Path(__file__).resolve().parent


def write(folder: Path) -> None:
    ready = ROOT / "spinalatlas" / "build.json"  # есть, когда пакет собирают из архива исходников, без git
    spec = importlib.util.spec_from_file_location("_build", ROOT / "spinalatlas" / "_build.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    data = json.loads(ready.read_text(encoding="utf-8")) if ready.is_file() else m.from_git(ROOT)
    if data and folder.is_dir():
        (folder / "build.json").write_text(json.dumps(data), encoding="utf-8")


class Build(build_py):
    def run(self):
        super().run()
        if not self.editable_mode:
            write(Path(self.build_lib) / "spinalatlas")


class Source(sdist):
    def make_release_tree(self, base_dir, files):
        super().make_release_tree(base_dir, files)
        write(Path(base_dir) / "spinalatlas")


setup(cmdclass={"build_py": Build, "sdist": Source})
