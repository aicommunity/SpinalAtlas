"""Собрать установщики Windows.

    python installer/build/build.py [lite] [client] [full] [--msbuild ПУТЬ]

Без имён собираются все три. Результат — installer/dist/<версия>/. Нужны CPython 3.13 x64, пакеты из build/requirements.txt,
колёса (installer/build/locks.py) и MSBuild с .NET Framework 4.7.2. По build.py из SmarTrain.
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

import fetch
import locks
import make_icon
import make_notices
import make_payload
import preflight
import version as version_mod
from common import DIST, INSTALLER, ROOT, WORK, fail, say, sha256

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


def msbuild(exe: str, project: Path, obj: str, **props) -> None:
    """Своя папка obj и bin на вариант: варианты собираются одновременно."""
    run([exe, project, "-nologo", "-v:quiet", "-t:Rebuild", "-p:Configuration=Release", f"-p:PythonExe={sys.executable}",
         f"-p:IntermediateOutputPath={WORK / 'obj' / obj}\\", f"-p:OutputPath={WORK / 'bin' / obj}\\", *(f"-p:{k}={v}" for k, v in props.items())])


def build_wheel() -> Path:
    for p in (ROOT / "build", ROOT / "spinalatlas.egg-info"):
        shutil.rmtree(p, ignore_errors=True)  # остатки прошлой сборки попали бы в пакет
    out = WORK / "wheel"
    shutil.rmtree(out, ignore_errors=True)
    run([sys.executable, "-m", "pip", "wheel", ROOT, "--no-deps", "--no-build-isolation", "-q", "-w", out])
    wheel = next(out.glob("spinalatlas-*.whl"))
    want = {p.relative_to(ROOT).as_posix() for p in (ROOT / "spinalatlas").rglob("*") if p.is_file() and "__pycache__" not in p.parts} | {"spinalatlas/build.json"}
    with zipfile.ZipFile(wheel) as z:
        got = {n for n in z.namelist() if n.startswith("spinalatlas/")}
    if got != want:
        fail(f"состав пакета не тот: {sorted(got ^ want)[:10]}")
    return wheel


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("variants", nargs="*", metavar="вариант")
    p.add_argument("--msbuild")
    a = p.parse_args()
    preflight.check(ROOT)
    variants = a.variants or list(make_payload.VARIANTS)
    if bad := set(variants) - set(make_payload.VARIANTS):
        p.error(f"нет такого варианта: {', '.join(bad)}")
    if sys.version_info[:2] != (3, 13) or sys.platform != "win32":
        fail("нужен CPython 3.13 x64 для Windows")
    exe, version, bid = find_msbuild(a.msbuild), version_mod.version(), version_mod.build_id()
    say(f"SpinalAtlas {version} ({bid})")
    shutil.rmtree(WORK, ignore_errors=True)
    WORK.mkdir(parents=True)
    fetch.main()
    wheel = build_wheel()
    docs = WORK / "docs"
    run([sys.executable, ROOT / "docs" / "build.py", docs])
    say(f"файлов лицензий: {make_notices.build(docs)}")
    icon = WORK / "app.ico"
    make_icon.main(icon)
    msbuild(exe, WINDOWS / "Launcher" / "Launcher.csproj", "launcher", IconFile=icon)
    launcher = WORK / "bin" / "launcher" / "launcher.exe"
    tools = [INSTALLER / "build" / "runtime_validation.py", *(locks.lock_path(q) for q in locks.PROFILES)]
    made = make_payload.build(version, wheel, docs, tools, WORK, variants)
    out = DIST / version
    out.mkdir(parents=True, exist_ok=True)
    for f in out.iterdir():  # папка целиком наша: только прежние установщики этой версии
        if f.name.startswith("SpinalAtlasSetup-") or f.suffix == ".bin" or f.name in ("SHA256SUMS.txt", "build-report.json"):
            f.unlink()
    files = []
    for v in variants:
        msbuild(exe, WINDOWS / "Setup" / "Setup.csproj", v, PayloadManifest=made[v]["manifest"], ProbePy=INSTALLER / "build" / "probe.py", LauncherExe=launcher, IconFile=icon, LiteEmbeddedPayload=made[v]["bundle"])
        target = out / NAMES[v].format(version)
        shutil.copy2(WORK / "bin" / v / "SpinalAtlasSetup.exe", target)
        files.append(target)
        for part in made[v]["parts"]:
            shutil.move(part, out / part.name)
            files.append(out / part.name)
    sums = {f.name: sha256(f) for f in files}
    (out / "SHA256SUMS.txt").write_text("".join(f"{h}  {n}\n" for n, h in sums.items()), encoding="utf-8", newline="\n")  # иначе sha256sum -c в Linux не найдёт файлы
    (out / "build-report.json").write_text(json.dumps({"version": version, "build_id": bid, "wheel": {"file": wheel.name, "sha256": sha256(wheel)},
        "locks": {q: sha256(locks.lock_path(q)) for q in locks.PROFILES}, "files": [{"name": f.name, "bytes": f.stat().st_size, "sha256": sums[f.name]} for f in files]}, indent=1), encoding="utf-8")
    shutil.copy2(wheel, out / wheel.name)
    for f in files:
        say(f"  {f.name}  {f.stat().st_size / 2**20:.0f} МБ")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
