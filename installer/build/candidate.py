"""Проверка комплекта по текущему чистому коммиту, его спискам зависимостей и манифестам внутри EXE."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import subprocess
import tarfile
import tempfile
import zipfile
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

import locks
import make_payload
import version
from common import INSTALLER, ROOT, artifacts, load_manifest, say, sha256

REPORT = "build-report.json"
SUMS = "SHA256SUMS.txt"


def git(*args: str) -> str:
    return subprocess.run(["git", "-C", str(ROOT), "-c", f"safe.directory={ROOT.as_posix()}", *args],
                          capture_output=True, encoding="utf-8", check=True, timeout=60).stdout.strip()


def clean_commit() -> str:
    if git("status", "--porcelain", "--untracked-files=normal"):
        raise RuntimeError("для сборки нужен чистый коммит, проверьте git status")
    return git("rev-parse", "HEAD")


@contextmanager
def output(dist: Path, number: str, commit: str):
    dist.mkdir(exist_ok=True, parents=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    target = dist / f"{number}-{commit[:12]}-{stamp}-{uuid4().hex[:6]}"
    with tempfile.TemporaryDirectory(prefix=".staging-", dir=dist) as temp:
        stage = Path(temp) / "artifacts"
        stage.mkdir()
        yield stage
        stage.rename(target)
    say(f"Результат: {target}")


def inventory(folder: Path) -> list:
    return [{"name": p.name, "bytes": p.stat().st_size, "sha256": sha256(p)}
            for p in sorted(folder.iterdir()) if p.name not in (REPORT, SUMS)]


def _sums(folder: Path, rows: list) -> str:
    return "".join(f"{r['sha256']}  {r['name']}\n" for r in rows) + f"{sha256(folder / REPORT)}  {REPORT}\n"


def write_report(folder: Path, data: dict) -> None:
    rows = inventory(folder)
    (folder / REPORT).write_text(json.dumps({**data, "files": rows}, indent=2, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n")
    (folder / SUMS).write_text(_sums(folder, rows), encoding="utf-8", newline="\n")


def verify_files(folder: Path) -> dict:
    report = json.loads((folder / REPORT).read_text(encoding="utf-8"))
    rows = inventory(folder)
    if rows != report["files"] or (folder / SUMS).read_bytes() != _sums(folder, rows).encode("utf-8"):
        raise ValueError("файлы, отчёт и контрольные суммы расходятся")
    return report


def check_notices(folder: Path, wheels: list[str]) -> None:
    text = (folder / "THIRD_PARTY_NOTICES.md").read_text(encoding="utf-8")
    for item in ("StarDist", "Cellpose", "outline-", "CPython", "Visual C++", "Veshchitskii"):
        if item not in text:
            raise ValueError(f"не найден источник {item} в уведомлениях")
    for name in ("THIRD_PARTY_NOTICES.md", "LICENSE"):
        if (folder / name).read_bytes() != (ROOT / name).read_bytes():
            raise ValueError(f"другая редакция {name}")
    index = (folder / "index.html").read_text(encoding="utf-8")
    if missing := [name for name in wheels if f"<td>{name}</td>" not in index]:
        raise ValueError(f"в перечне лицензий нет {missing}")


def _packages(folder: Path, number: str, commit: str) -> Path:
    wheel = folder / f"spinalatlas-{number}-py3-none-any.whl"
    source = folder / f"spinalatlas-{number}.tar.gz"
    want = set(git("ls-files", "-z", "--", "spinalatlas").strip("\0").split("\0")) | {"spinalatlas/build.json"}
    with zipfile.ZipFile(wheel) as z, tarfile.open(source, "r:gz") as t:
        pkg = {name for name in z.namelist() if name.startswith("spinalatlas/")}
        files = {f.name.partition("/")[2]: f for f in t if f.isfile()}
        if want != pkg or want != {n for n in files if n.startswith("spinalatlas/")}:
            raise ValueError("состав wheel или sdist не соответствует коммиту")
        for name in sorted(want):
            data = z.read(name)
            if data != t.extractfile(files[name]).read():
                raise ValueError(f"разные файлы в wheel и sdist: {name}")
            if name == "spinalatlas/build.json":
                info = json.loads(data)
                if info.get("full_commit") != commit or info["commit"] != commit[:7] or info["changed"]:
                    raise ValueError("неверный коммит в build.json")
            elif data != (ROOT / name).read_bytes():
                raise ValueError(f"файл изменился после сборки: {name}")
        for name in ("THIRD_PARTY_NOTICES.md", "LICENSE"):
            expected = (ROOT / name).read_bytes()
            if z.read(f"spinalatlas-{number}.dist-info/licenses/{name}") != expected or t.extractfile(files[name]).read() != expected:
                raise ValueError(f"расхождение уведомлений: {name}")
    return wheel


def read_payload(exe: Path) -> bytes:
    """Читаем ресурс без запуска мастера и без распаковки комплекта."""
    ps = ("$ErrorActionPreference='Stop'; $a=[Reflection.Assembly]::LoadFile($env:SA_VERIFY_EXE); "
          "$s=$a.GetManifestResourceStream('payload.json'); $m=New-Object IO.MemoryStream; $s.CopyTo($m); "
          "$b=$m.ToArray(); [Console]::OpenStandardOutput().Write($b,0,$b.Length)")
    data = subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", ps], check=True,
                          env={**os.environ, "SA_VERIFY_EXE": str(exe.resolve())}, capture_output=True, timeout=90)
    return data.stdout


def models() -> dict:
    resources = ROOT / "spinalatlas/resources"
    result = json.loads((resources / "models.json").read_text(encoding="utf-8"))
    for item, path in ((result["cellpose"], load_manifest()["cellpose"]), (result["stardist"], None)):
        if path is not None:
            same = all(item[k] == path[k] for k in ("file", "sha256", "size"))
        else:
            model = resources / "models" / item["file"]
            same = model.stat().st_size == item["size"] and sha256(model) == item["sha256"]
        if not same:
            raise ValueError("разные сведения о модели " + item["file"])
    for i in range(1, 4):
        model = resources / "models" / f"outline-{i}.onnx"
        result[model.stem] = {"file": model.name, "size": model.stat().st_size, "sha256": sha256(model)}
    return result


def offline_files(exe: Path, manifest: dict) -> list[str]:
    """Минимальный набор для переноса на автономный компьютер по манифесту конкретного EXE."""
    files = [exe.name]
    allowed = {"common", *manifest["profiles"]}
    for row in manifest["artifacts"]:
        parts = row["full_parts"]
        embedded = bool(row.get("embedded_entry") and row.get("embedded_bundle") == make_payload.BUNDLE)
        if (row["sources"] or row["mirror_parts"] or embedded == bool(parts) or not row["profiles"] or
                not set(row["profiles"]) <= allowed or any(p["url"] for p in parts) or
                (parts and sum(p["size"] for p in parts) != row["size"])):
            raise ValueError(f"{exe.name}: неверный состав автономного комплекта для {row['file']}")
        files.extend(p["file"] for p in parts)
    return files


def inspect(folder: Path, variants: list[str], commit: str, docs: Path | None = None) -> dict:
    number, bid = version.version(), version.build_id()
    if clean_commit() != commit or bid != "g" + commit[:12]:
        raise ValueError("коммит изменился во время сборки")
    wheel = _packages(folder, number, commit)
    wheel_hash = sha256(wheel)
    wanted = {wheel.name, f"spinalatlas-{number}.tar.gz"}
    dependencies = {q: locks.read_lock(q) for q in make_payload.profiles_for(variants)}
    external = artifacts(load_manifest())
    manifests = {}
    offline = {}
    for variant in variants:
        if variant in make_payload.UPDATES:
            profile_name = make_payload.UPDATE_VARIANTS[variant][0]
            matches = sorted(folder.glob(f"SpinalAtlasUpdate-{number}-from-*-x64-{profile_name}.exe"))
            if len(matches) != 1:
                raise ValueError(f"ожидался один пакет обновления для {variant}, найдено: {[m.name for m in matches]}")
            exe = matches[0]
        else:
            exe = folder / f"SpinalAtlasSetup-{number}-x64-{variant}.exe"
        wanted.add(exe.name)
        raw = read_payload(exe)
        manifest = json.loads(raw)
        if (manifest["version"], manifest["build_id"], manifest["distribution_type"]) != (number, bid, variant):
            raise ValueError(f"неверная версия или тип {exe.name}")
        if set(manifest["profiles"]) != set(make_payload.VARIANTS[variant]):
            raise ValueError(f"неверные профили {exe.name}")
        if variant in make_payload.UPDATES:
            update_base = manifest.get("update_base")
            if not isinstance(update_base, dict) or not update_base.get("from_versions"):
                raise ValueError(f"в {exe.name} отсутствует update_base")
            expected_exe = make_payload.exe_name(variant, number, update_base["from_versions"])
            if exe.name != expected_exe:
                raise ValueError(f"имя {exe.name} не соответствует update_base ({expected_exe})")
            if update_base.get("python_version") != manifest["python"]["version"]:
                raise ValueError(f"неверная версия Python в update_base {exe.name}")
        if variant != "lite":
            offline[variant] = offline_files(exe, manifest)
        manifests[variant] = hashlib.sha256(raw).hexdigest()
        for profile, spec in manifest["profiles"].items():
            rows = {r["file"]: r for r in manifest["artifacts"] if "common" in r["profiles"] or profile in r["profiles"]}
            if spec["lock"]["sha256"] != sha256(locks.lock_path(profile)) or rows[wheel.name]["sha256"] != wheel_hash:
                raise ValueError(f"подмена пакета или списка {profile}")
            wheels = {n: row["sha256"] for n, row in rows.items() if row["kind"] == "wheel" and n != wheel.name}
            wheel_map = {"==".join(locks.identity(Path(n))): h for n, h in wheels.items()}
            if variant in make_payload.UPDATES:
                if len(wheels) != spec["wheel_count"] or not all(dependencies[profile].get(k) == h for k, h in wheel_map.items()):
                    raise ValueError(f"в {variant} некорректный дельта-набор пакетов {profile}")
                base_profile = manifest["update_base"]["profiles"].get(profile, {})
                if sorted(wheels) != sorted(base_profile.get("changed_wheels", [])):
                    raise ValueError(f"в {variant} список changed_wheels расходится с артефактами")
                if any(r["kind"] == "python" for r in rows.values()):
                    raise ValueError(f"в {variant} не должно быть архива Python")
            else:
                if wheel_map != dependencies[profile] or len(wheels) != spec["wheel_count"]:
                    raise ValueError(f"в {variant} изменились пакеты {profile}")
            if docs is not None:
                check_notices(docs / "licenses", list(wheels))
                for archive in (docs.parent / "docs.zip", docs.parent / variant / "runtime-validation.zip"):
                    if rows[archive.name]["sha256"] != sha256(archive):
                        raise ValueError(f"{archive.name} в манифесте не совпадает с проверенным комплектом")
            reused_by_file = {r["file"]: r for r in manifest.get("update_base", {}).get("reused_artifacts", [])}
            for item in external:
                if not ("common" in item["profiles"] or profile in item["profiles"]):
                    continue
                if variant in make_payload.UPDATES:
                    if item["kind"] == "python":
                        continue
                    source_row = rows.get(item["file"]) or reused_by_file.get(item["file"])
                    if source_row is None or source_row["sha256"] != item["sha256"]:
                        raise ValueError(f"в {variant} не совпадает {item['file']}")
                elif rows[item["file"]]["sha256"] != item["sha256"]:
                    raise ValueError(f"не совпадает {item['file']}")
        for row in manifest["artifacts"]:
            joined = hashlib.sha256()
            for part in row["full_parts"]:
                path = folder / part["file"]
                chunk_hash = hashlib.sha256()
                with path.open("rb") as stream:
                    while chunk := stream.read(1024 * 1024):
                        joined.update(chunk)
                        chunk_hash.update(chunk)
                if path.stat().st_size != part["size"] or chunk_hash.hexdigest() != part["sha256"]:
                    raise ValueError(f"не совпадает часть {path.name}")
                wanted.add(path.name)
            if row["full_parts"] and joined.hexdigest() != row["sha256"]:
                raise ValueError(f"неверная последовательность частей {row['file']}")
    if {p.name for p in folder.iterdir()} - {REPORT, SUMS} != wanted:
        raise ValueError("состав каталога не соответствует манифестам")
    return {"version": number, "commit": commit, "build_id": bid, "wheel": {"file": wheel.name, "sha256": wheel_hash},
            "variants": variants, "payload_sha256": manifests, "offline_files": offline, "locks": {q: sha256(locks.lock_path(q)) for q in dependencies},
            "dependencies": dependencies, "models": models(), "external": external, "notices_sha256": sha256(ROOT / "THIRD_PARTY_NOTICES.md"),
            "build_requirements_sha256": sha256(INSTALLER / "build/requirements.txt")}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    folder = parser.parse_args().folder
    data = verify_files(folder)
    base_set = set(make_payload.ALL_INSTALLERS)
    full_set = base_set | set(make_payload.UPDATES)
    got_set = set(data["variants"])
    if got_set not in (base_set, full_set):
        raise ValueError("частичная сборка не является полным кандидатом")
    data.pop("files")
    if inspect(folder, data["variants"], data["commit"]) != data:
        raise ValueError("отчёт не соответствует коммиту и содержимому установщиков")
    say(f"Проверен комплект {data['version']}, {data['commit']} ({len(data['variants'])} вариантов)")


if __name__ == "__main__":
    main()
