"""Версия установщика: из spinalatlas/__init__.py и git. Пишет Version.g.cs перед каждой сборкой C#."""
from __future__ import annotations

import argparse
import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def version() -> str:
    return re.search(r'__version__ = "([^"]+)"', (ROOT / "spinalatlas" / "__init__.py").read_text(encoding="utf-8")).group(1)


def build_id() -> str:
    def git(*a):
        return subprocess.run(["git", "-C", str(ROOT), "-c", f"safe.directory={ROOT.as_posix()}", *a], capture_output=True, text=True, timeout=30, check=True).stdout.strip()
    try:
        return "g" + git("rev-parse", "--short=12", "HEAD") + ("-dirty" if git("status", "--porcelain") else "")
    except (OSError, subprocess.SubprocessError):
        return "nogit"


def label() -> str:
    """Та же подпись сборки, что в самой программе."""
    import importlib.util
    spec = importlib.util.spec_from_file_location("_build", ROOT / "spinalatlas" / "_build.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m.build() or "без git"


def numeric(v: str) -> str:
    m = re.match(r"(\d+)\.(\d+)\.(\d+)", v)
    return ".".join(m.groups()) + ".0" if m else "0.0.0.0"


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--cs", type=Path, required=True)
    path, v, b = p.parse_args().cs, version(), build_id()
    n = numeric(v)
    human = label()
    text = f"""// Создано installer/build/version.py, вручную не править.
using System.Reflection;

[assembly: AssemblyVersion("{n}")]
[assembly: AssemblyFileVersion("{n}")]
[assembly: AssemblyInformationalVersion("{v}+{b}")]

namespace SpinalAtlas.Setup
{{
    internal static class BuildVersion
    {{
        public const string Text = "{v}";
        public const string BuildId = "{b}";
        public const string Title = "{v}, сборка {human}";
    }}
}}
"""
    path.parent.mkdir(parents=True, exist_ok=True)
    if not path.exists() or path.read_text(encoding="utf-8") != text:
        path.write_text(text, encoding="utf-8")


if __name__ == "__main__":
    main()
