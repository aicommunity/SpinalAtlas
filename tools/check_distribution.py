"""Проверка Python-поставки без установки в систему. Запуск и подготовка кэша описаны в docs/dev/release.md."""
from __future__ import annotations

import argparse
import base64
import csv
import hashlib
import io
import json
import os
import platform
import subprocess
import sys
import tarfile
import zipfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path


def require(ok, message: str) -> None:
    if not ok:
        raise ValueError(message)


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def inspect(source: Path, wheel: Path, sdist: Path, output: Path) -> str:
    """Сверить каждый файл поставки с коммитом, включая ресурсы, лицензии и RECORD."""
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import check_open

    def git(*args: str) -> str:
        return subprocess.check_output(["git", "-c", f"safe.directory={source.as_posix()}", "-C", source, *args], encoding="utf-8").strip("\n")

    require(not git("status", "--porcelain"), "проверка требует чистой копии коммита")
    commit = git("rev-parse", "HEAD")
    want = set(git("ls-files", "-z", "--", "spinalatlas").strip("\0").split("\0")) | {"spinalatlas/build.json"}
    summary = {"commit": commit, "artifacts": {p.name: sha(p.read_bytes()) for p in (wheel, sdist)}}
    inventory, problems = {}, []
    with zipfile.ZipFile(wheel) as z, tarfile.open(sdist, "r:gz") as t:
        files = {f.name.partition("/")[2]: f for f in t if f.isfile()}
        require(len(files) == len([f for f in t if f.isfile()]), "повторы имён в sdist")
        require(len(z.namelist()) == len(set(z.namelist())), "повторы имён в wheel")
        require({n for n in files if n.startswith("spinalatlas/")} == want, "отличается состав sdist")
        require({n for n in z.namelist() if n.startswith("spinalatlas/")} == want, "отличается состав wheel")
        record = next(n for n in z.namelist() if n.endswith(".dist-info/RECORD"))
        prefix = record.rpartition("/")[0]
        index = {n: (h, size) for n, h, size in csv.reader(io.StringIO(z.read(record).decode()))}
        require(set(index) == set(z.namelist()), "не совпадает состав RECORD")
        for n in z.namelist():
            data = z.read(n)
            if n != record:
                digest = base64.urlsafe_b64encode(hashlib.sha256(data).digest()).decode().rstrip("=")
                require(index[n] == (f"sha256={digest}", str(len(data))), f"неверная запись RECORD для {n}")
            inventory[f"wheel/{n}"] = sha(data)
            problems.extend(check_open.problems(n, data, set()))
        for n, f in files.items():
            data = t.extractfile(f).read()
            inventory[f"sdist/{n}"] = sha(data)
            problems.extend(check_open.problems(n, data, set()))
            if n in want:
                require(data == z.read(n), f"в sdist и wheel различается {n}")
                if n == "spinalatlas/build.json":
                    info = json.loads(data)
                    require(info["full_commit"] == commit and info["commit"] == commit[:7] and not info["changed"], "не совпал коммит")
                else:
                    require(data == (source / n).read_bytes(), f"в исходниках отличается {n}")
        for name in ("LICENSE", "THIRD_PARTY_NOTICES.md"):
            require(z.read(f"{prefix}/licenses/{name}") == (source / name).read_bytes() == t.extractfile(files[name]).read(),
                    f"не совпали уведомления {name}")
        model = json.loads(z.read("spinalatlas/resources/models.json"))["stardist"]
        require(sha(z.read("spinalatlas/resources/models/" + model["file"])) == model["sha256"], "изменены веса StarDist")
        notice = z.read(f"{prefix}/licenses/THIRD_PARTY_NOTICES.md").decode()
        for token in ("10.3389/fnana.2022.1034395", "10.31857/S0869813925060101", "StarDist", "Cellpose", "outline-1", "CC BY 4.0", "BSD-3-Clause"):
            require(token in notice, f"проверьте атрибуцию {token}")
    require(not problems, "\n".join(problems))
    summary.update(package_files=len(want), files=inventory)
    (output / "inventory.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    return commit


def smoke(commit: str) -> None:
    """Этот код запускается только интерпретатором из новой среды в пустом рабочем каталоге."""
    from importlib.metadata import distributions

    import spinalatlas
    from spinalatlas._build import info
    from spinalatlas.core import io as atlas_io
    from spinalatlas.core import pipeline, synthetic
    from spinalatlas.core.paths import init_workspace, use_workspace
    from spinalatlas.learn import catalog
    from spinalatlas.tasks.builtin import MyelinParams

    require(sys.prefix != sys.base_prefix and Path(spinalatlas.__file__).resolve().is_relative_to(Path(sys.prefix).resolve()), "пакет загружен не из чистой среды")
    require(info().get("full_commit") == commit, "установлена другая сборка")
    require(len(catalog.load()["units"]) == 24, "не загружается курс")
    licenses = {}
    for package in distributions():
        name, meta = package.metadata["Name"], package.metadata
        files = [str(n) for n in package.files or [] if any(t in str(n).lower() for t in ("/license", "/copying", "/notice"))]
        licenses[name] = {"version": package.version, "files": files, "license": meta.get("License-Expression") or meta.get("License")}
        require(files or licenses[name]["license"], f"проверьте лицензию {name}")
    Path("licenses.json").write_text(json.dumps(licenses, ensure_ascii=False, indent=2), encoding="utf-8")
    with use_workspace(init_workspace()) as ws:
        img, truth = synthetic.section("L4_M", "myelin", 3)
        atlas_io.imwrite("images/section.png", img)
        cfg = {"id": "test", "image": "images/section.png", "stain": "myelin", "specimen": {"species": "кошка"},
               "um_per_px": 4.0, "level": MyelinParams(image="images/section.png").level(), "candidates": 2, "min_agreement": 0.7}
        result = pipeline.run_config(cfg, ws / "result")["result"]
        require(not result["level"]["refused"] and result["level"]["best_segment"] == truth["segment"], "не совпал сегмент открытого примера")
        require(all((ws / "result" / n).is_file() for n in ("result.json", "report.html", "contours.geojson")), "неполный отчёт")
        print(json.dumps({"python": sys.version, "platform": platform.platform(), "package": spinalatlas.__version__, "commit": commit,
                          "dependencies": len(licenses), "segment": truth["segment"]}))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("dist", type=Path)
    parser.add_argument("--source", type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument("--out", type=Path, required=True, help="Новая папка вне исходников")
    parser.add_argument("--python", type=Path, action="append", required=True, help="Путь к интерпретатору. Можно указать несколько раз.")
    parser.add_argument("--wheels", type=Path, action="append", required=True, help="Кэш зависимостей. {abi} заменяется номером, например 312.")
    parser.add_argument("--workers", type=int, default=1)
    args = parser.parse_args()
    out, source = args.out.resolve(), args.source.resolve()
    require(not out.is_relative_to(source), "результаты должны быть вне исходников")
    out.mkdir(parents=True)
    wheel, = args.dist.resolve().glob("spinalatlas-*.whl")
    sdist, = args.dist.resolve().glob("spinalatlas-*.tar.gz")
    commit = inspect(source, wheel, sdist, out)
    targets = []
    for exe in args.python:
        abi = subprocess.check_output([exe, "-I", "-c", "import sys;print('%d%d'%sys.version_info[:2])"], text=True).strip()
        require(abi not in {i[0] for i in targets}, f"дважды указан Python {abi}")
        targets.extend((abi, exe.absolute(), package) for package in (wheel, sdist))

    def check(target) -> dict:
        abi, exe, package = target
        folder = out / (abi + ("-wheel" if package == wheel else "-sdist"))
        folder.mkdir()
        env = {k: v for k, v in os.environ.items() if not k.startswith(("SPINALATLAS_", "PIP_", "PYTHON"))}
        env.update(PIP_DISABLE_PIP_VERSION_CHECK="1", PIP_NO_INDEX="1", PIP_CONFIG_FILE=os.devnull, PYTHONUTF8="1",
                   SPINALATLAS_HOME=str(folder / "workspace"), SPINALATLAS_CONFIG=str(folder / "config"), SPINALATLAS_LEARN=str(folder / "learn"))
        cache = [str(p.absolute()).replace("{abi}", abi) for p in args.wheels]
        venv = folder / "env"
        python = venv / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
        with (folder / "test.log").open("wb") as log:
            def run(cmd):
                subprocess.run(cmd, check=True, stdout=log, stderr=subprocess.STDOUT, cwd=folder, env=env, timeout=600)
            try:
                run([exe, "-I", "-m", "venv", "--without-pip", venv])
                pip = [sys.executable, "-I", "-m", "pip", "--python", python]
                run([*pip, "install", "--no-cache-dir", "--no-index", *[q for path in cache for q in ("--find-links", path)], package])
                run([*pip, "check"])
                run([python, "-I", "-m", "spinalatlas", "--version"])
                run([python, "-I", Path(__file__).resolve(), "--smoke", commit])
                return {"case": folder.name, "passed": True}
            except (subprocess.SubprocessError, OSError) as exc:
                return {"case": folder.name, "passed": False, "error": str(exc)}
    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        results = list(pool.map(check, targets))
    report = json.dumps({"commit": commit, "platform": platform.platform(), "results": results}, indent=2, ensure_ascii=False)
    (out / "report.json").write_text(report, encoding="utf-8")
    print(report)
    return int(any(not row["passed"] for row in results))


if __name__ == "__main__":
    if sys.argv[1:2] == ["--smoke"]:
        smoke(sys.argv[2])
    else:
        raise SystemExit(main())
