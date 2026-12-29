"""Собрать установщики Windows.

    python installer/build/build.py [lite] [client] [full] [full-cpu] [--msbuild ПУТЬ]

Без имён собираются все четыре. Результат — новый каталог в installer/dist/. Нужны CPython 3.13 x64, пакеты из build/requirements.txt,
колёса (installer/build/locks.py) и MSBuild с .NET Framework 4.7.2. По build.py из SmarTrain.
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
from importlib import metadata
from pathlib import Path

import candidate
import fetch
import locks
import make_icon
import make_notices
import make_payload
import preflight
import version as version_mod
from common import CACHE, DIST, INSTALLER, ROOT, fail, say

WINDOWS = INSTALLER / "windows"
NAMES = {v: f"SpinalAtlasSetup-{{}}-x64-{v}.exe" for v in make_payload.VARIANTS}


def run(cmd, **kw) -> None:
    say("> " + " ".join(map(str, cmd)))
    env = {k: v for k, v in os.environ.items() if k not in ("PYTHONHOME", "PYTHONPATH")} | {"PYTHONIOENCODING": "utf-8"}
    if (r := subprocess.run([str(c) for c in cmd], env=env, **kw)).returncode:
        fail(f"код {r.returncode}: {Path(str(cmd[0])).name}")


def find_msbuild(explicit: str | None) -> str:
    if explicit or (explicit := shutil.which("msbuild")):
        return explicit
    where = Path(os.environ.get("ProgramFiles(x86)", "C:/Program Files (x86)")) / "Microsoft Visual Studio/Installer/vswhere.exe"
    if where.exists():
        r = subprocess.run([str(where), "-latest", "-products", "*", "-find", r"MSBuild\**\Bin\MSBuild.exe"], capture_output=True, text=True)
        if r.stdout.strip():
            return r.stdout.splitlines()[0]
    fail("не найден MSBuild: нужны Visual Studio или Build Tools")
    raise AssertionError


def msbuild(work: Path, exe: str, project: Path, obj: str, **props) -> None:
    """Своя папка obj и bin на вариант: варианты собираются одновременно."""
    run([exe, project, "-nologo", "-v:quiet", "-t:Rebuild", "-p:Configuration=Release", f"-p:PythonExe={sys.executable}",
         f"-p:IntermediateOutputPath={work / 'obj' / obj}\\", f"-p:OutputPath={work / 'bin' / obj}\\", *(f"-p:{k}={v}" for k, v in props.items())])


def build_packages(work: Path, out: Path, commit: str) -> Path:
    """Чистая копия отслеживаемых исходников. Старые build/ и egg-info сборке не принадлежат."""
    src = work / "src"
    names = candidate.git("ls-files", "-z", "--", "spinalatlas", "pyproject.toml", "setup.py", "README.md", "LICENSE", "THIRD_PARTY_NOTICES.md")
    for name in names.strip("\0").split("\0"):
        path = src / name
        path.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(ROOT / name, path)
    info = {"commit": commit[:7], "full_commit": commit, "date": candidate.git("log", "-1", "--format=%cd", "--date=format:%Y-%m-%d"), "changed": False}
    (src / "spinalatlas/build.json").write_text(json.dumps(info), encoding="utf-8")
    # build собирает sdist и из него wheel. Сама среда создана по build/requirements.txt.
    run([sys.executable, "-I", "-m", "build", "--no-isolation", "--outdir", out, src], cwd=work)
    return next(out.glob("spinalatlas-*.whl"))


def assemble(work: Path, out: Path, commit: str, variants: list[str], exe: str) -> None:
    version = version_mod.version()
    fetch.main()
    wheel = build_packages(work, out, commit)
    docs = work / "docs"
    run([sys.executable, ROOT / "docs/build.py", docs])
    profiles = make_payload.profiles_for(variants)
    say(f"файлов лицензий: {make_notices.build(docs, profiles)}")
    icon = work / "app.ico"
    make_icon.main(icon)
    msbuild(work, exe, WINDOWS / "Launcher/Launcher.csproj", "launcher", IconFile=icon)
    launcher = work / "bin/launcher/launcher.exe"
    tools = [INSTALLER / "build/runtime_validation.py", *(locks.lock_path(q) for q in profiles)]
    made = make_payload.build(version, wheel, docs, tools, work, variants)
    for v in variants:
        msbuild(work, exe, WINDOWS / "Setup/Setup.csproj", v, PayloadManifest=made[v]["manifest"], ProbePy=INSTALLER / "build/probe.py",
                LauncherExe=launcher, IconFile=icon, LiteEmbeddedPayload=made[v]["bundle"])
        shutil.copy2(work / "bin" / v / "SpinalAtlasSetup.exe", out / NAMES[v].format(version))
    # У Full и Full CPU совпадают части одних и тех же файлов, например весов Cellpose.
    for part in sorted({part for v in variants for part in made[v]["parts"]}):
        shutil.move(part, out / part.name)
    candidate.write_report(out, candidate.inspect(out, variants, commit, docs))
    candidate.verify_files(out)
    if candidate.clean_commit() != commit:
        fail("во время сборки изменился коммит")


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("variants", nargs="*", metavar="вариант")
    p.add_argument("--msbuild")
    a = p.parse_args()
    variants = a.variants or list(make_payload.VARIANTS)
    if bad := set(variants) - set(make_payload.VARIANTS):
        p.error(f"нет такого варианта: {', '.join(bad)}")
    if len(variants) != len(set(variants)):
        p.error("состав повторяется")
    if sys.version_info[:2] != (3, 13) or sys.platform != "win32" or sys.maxsize <= 2**32:
        fail("нужен CPython 3.13 x64 для Windows")
    commit = candidate.clean_commit()
    preflight.check(ROOT)
    for line in (INSTALLER / "build/requirements.txt").read_text(encoding="utf-8").splitlines():
        name, _, expected = line.partition("==")
        if metadata.version(name) != expected:
            fail(f"для сборки нужен {line}")
    for profile in make_payload.profiles_for(variants):
        wheels = locks.verify(profile)
        if set(locks.urls(profile)) != {w.name for w in wheels}:
            fail(f"нужны адреса всех колёс: locks.py {profile} --restore")
    exe = find_msbuild(a.msbuild)
    say(f"SpinalAtlas {version_mod.version()} ({commit})")
    CACHE.mkdir(parents=True, exist_ok=True)
    with candidate.output(DIST, version_mod.version(), commit) as out, tempfile.TemporaryDirectory(prefix="work-", dir=CACHE) as directory:
        assemble(Path(directory), out, commit, variants, exe)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
