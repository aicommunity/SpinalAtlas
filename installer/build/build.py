"""Собрать установщики Windows.

    python installer/build/build.py [lite] [client] [full] [full-cpu] [update-cpu] [update-cuda] [--from REF_OR_REPORT ...] [--msbuild ПУТЬ]

Без имён собираются четыре основных установщика (lite, client, full, full-cpu).
Для update-cpu / update-cuda укажите базовую версию через --from (git tag/commit или build-report.json).
Результат — новый каталог в installer/dist/. Нужны CPython 3.13 x64, пакеты из build/requirements.txt,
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
import zipfile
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
from common import CACHE, DIST, INSTALLER, ROOT, fail, say, sha256

WINDOWS = INSTALLER / "windows"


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


def assemble(work: Path, out: Path, commit: str, variants: list[str], exe: str, *,
             bases: list[dict] | None = None) -> dict:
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
    tools = [INSTALLER / "build/runtime_validation.py", INSTALLER / "build/relocate_runtime.py", *(locks.lock_path(q) for q in profiles)]
    made = make_payload.build(version, wheel, docs, tools, work, variants, bases=bases)
    for v in variants:
        msbuild(work, exe, WINDOWS / "Setup/Setup.csproj", v, PayloadManifest=made[v]["manifest"], ProbePy=INSTALLER / "build/probe.py",
                LauncherExe=launcher, IconFile=icon, LiteEmbeddedPayload=made[v]["bundle"])
        shutil.copy2(work / "bin" / v / "SpinalAtlasSetup.exe", out / made[v]["exe_name"])
    # У Full, Full CPU и update-* могут совпадать части одних и тех же файлов.
    for part in sorted({part for v in variants for part in made[v]["parts"]}):
        shutil.move(part, out / part.name)
    report = candidate.inspect(out, variants, commit, docs)
    candidate.write_report(out, report)
    candidate.verify_files(out)
    if candidate.clean_commit() != commit:
        fail("во время сборки изменился коммит")
    return report


def pack_portable_zips(bundle_dir: Path, report: dict) -> None:
    """Упаковывает автономные варианты (full, full-cpu, update-*) в переносимые ZIP-архивы с README."""
    for variant, files in report.get("offline_files", {}).items():
        if not files or variant == "client":
            continue
        exe_file = files[0]
        zip_path = bundle_dir.parent / f"{Path(exe_file).stem}.zip"
        readme = (
            f"SpinalAtlas {report['version']} ({variant})\r\n\r\n"
            "Распакуйте ВСЕ файлы из этого архива в одну папку перед запуском.\r\n"
            f"Затем запустите {exe_file}.\r\n"
        ).encode("utf-8")
        with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_STORED) as zf:
            zf.writestr("README.txt", readme)
            for name in files:
                zf.write(bundle_dir / name, name)
        (zip_path.with_suffix(".zip.sha256")).write_text(f"{sha256(zip_path)}  {zip_path.name}\n", encoding="utf-8", newline="\n")
        say(f"Переносимый архив: {zip_path}")


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("variants", nargs="*", metavar="вариант")
    p.add_argument("--from", dest="from_bases", action="append", default=[], metavar="REF_OR_REPORT",
                   help="базовая версия (git tag/commit или build-report.json) для update-cpu/update-cuda")
    p.add_argument("--zip", dest="make_zip", action="store_true",
                   help="создать переносимый ZIP-архив с README и SHA-256 для автономных вариантов")
    p.add_argument("--msbuild")
    a = p.parse_args()
    variants = a.variants or list(make_payload.ALL_INSTALLERS)
    if bad := set(variants) - set(make_payload.VARIANTS):
        p.error(f"нет такого варианта: {', '.join(bad)}")
    if len(variants) != len(set(variants)):
        p.error("состав повторяется")
    if any(v in make_payload.UPDATES for v in variants) and not a.from_bases:
        p.error("для update-cpu/update-cuda укажите базовую версию через --from <git-ref|build-report.json>")
    if sys.version_info[:2] != (3, 13) or sys.platform != "win32" or sys.maxsize <= 2**32:
        fail("нужен CPython 3.13 x64 для Windows")
    commit = candidate.clean_commit()
    preflight.check(ROOT)
    bases = [make_payload.load_base(spec) for spec in a.from_bases] if a.from_bases else None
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
    report: dict | None = None
    target_dir: Path | None = None
    with candidate.output(DIST, version_mod.version(), commit) as out, tempfile.TemporaryDirectory(prefix="work-", dir=CACHE) as directory:
        report = assemble(Path(directory), out, commit, variants, exe, bases=bases)
        target_dir = out
    if a.make_zip and report is not None and target_dir is not None:
        prefix = f"{version_mod.version()}-{commit[:12]}-"
        latest = max(
            (d for d in DIST.iterdir() if d.is_dir() and d.name.startswith(prefix) and (d / candidate.REPORT).is_file()),
            key=lambda d: d.stat().st_mtime,
        )
        pack_portable_zips(latest, report)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
