"""Состав установщиков: манифест, встроенный архив и внешние части не больше 512 МБ.

Варианты:
  lite         встроено то, чего нет у издателей (сама программа, документация) и VC Runtime; остальное скачивается
  client       только клиент и курс, всё встроено, интернет не нужен
  full         все составы; мелкое встроено, крупное лежит рядом частями .bin
  full-cpu     автономная установка только для процессора, без колёс CUDA
  update-cpu   автономное дельта-обновление профиля cpu с базовой версии (--from)
  update-cuda  автономное дельта-обновление профиля cuda с базовой версии (--from)
По make_payload.py из SmarTrain.
"""
from __future__ import annotations

import hashlib
import json
import re
import subprocess
import tarfile
import zipfile
from dataclasses import dataclass, field
from pathlib import Path

import locks
import tomllib
import version as version_mod
from common import ARTIFACT_CACHE, ROOT, artifacts, load_manifest, safe_relative, say, sha256

EMBED_LIMIT = 150 * 2**20  # файлы крупнее лежат рядом с установщиком
BUNDLE = "lite-payload.zip"  # имя ресурса внутри установщика, см. Setup.csproj
ALL_INSTALLERS = ("lite", "client", "full", "full-cpu")
UPDATE_VARIANTS = {"update-cpu": ("cpu",), "update-cuda": ("cuda",)}
UPDATES = set(UPDATE_VARIANTS)
VARIANTS = {
    "lite": ("client", "cpu", "cuda"),
    "client": ("client",),
    "full": ("client", "cpu", "cuda"),
    "full-cpu": ("cpu",),
    **UPDATE_VARIANTS,
}
FULL = {"full", "full-cpu"}
OFFLINE = FULL | UPDATES


def profiles_for(variants: list[str]) -> tuple[str, ...]:
    return tuple(dict.fromkeys(p for variant in variants for p in VARIANTS[variant]))


def exe_name(variant: str, version: str, from_versions: list[str] | None = None) -> str:
    if variant in UPDATES:
        profile = UPDATE_VARIANTS[variant][0]
        base_tag = "-".join(from_versions or ["prev"])
        return f"SpinalAtlasUpdate-{version}-from-{base_tag}-x64-{profile}.exe"
    return f"SpinalAtlasSetup-{version}-x64-{variant}.exe"


def parse_lock_text(text: str, source: str = "<lock>") -> dict[str, str]:
    out: dict[str, str] = {}
    for line in text.splitlines():
        if line and not line.startswith("#"):
            name, sep, digest = line.partition(" --hash=sha256:")
            if not sep or "==" not in name or len(digest) != 64:
                raise ValueError(f"некорректная строка {source}: {line}")
            out[name] = digest
    return out


def _git_show(ref: str, relpath: str) -> bytes:
    proc = subprocess.run(
        ["git", "-C", str(ROOT), "-c", f"safe.directory={ROOT.as_posix()}", "show", f"{ref}:{relpath}"],
        capture_output=True,
        timeout=60,
    )
    if proc.returncode != 0:
        err = proc.stderr.decode("utf-8", errors="replace").strip()
        raise ValueError(f"не удалось прочитать {ref}:{relpath} из git: {err}")
    return proc.stdout


def load_base(spec: str) -> dict:
    """Читает описание базового релиза из build-report.json или git-ссылки (tag/commit)."""
    path = Path(spec)
    if path.is_file():
        data = json.loads(path.read_text(encoding="utf-8"))
        external = list(data["external"])
        py_item = next((e for e in external if e.get("kind") == "python"), None)
        if py_item is None or not py_item.get("version"):
            raise ValueError(f"в {path} нет описания python")
        return {
            "version": data["version"],
            "python_version": py_item["version"],
            "locks": dict(data["locks"]),
            "dependencies": {p: dict(d) for p, d in data["dependencies"].items()},
            "external": external,
        }

    init_text = _git_show(spec, "spinalatlas/__init__.py").decode("utf-8")
    m_ver = re.search(r'__version__\s*=\s*"([^"]+)"', init_text)
    if not m_ver:
        raise ValueError(f"в {spec}:spinalatlas/__init__.py не найдена __version__")
    manifest = tomllib.loads(_git_show(spec, "installer/payload.toml").decode("utf-8"))
    locks_sha: dict[str, str] = {}
    deps: dict[str, dict[str, str]] = {}
    for p in ("client", "cpu", "cuda"):
        raw = _git_show(spec, f"installer/locks/{p}.lock")
        locks_sha[p] = hashlib.sha256(raw).hexdigest()
        deps[p] = parse_lock_text(raw.decode("utf-8"), f"{spec}:{p}.lock")
    return {
        "version": m_ver.group(1),
        "python_version": manifest["product"]["python_version"],
        "locks": locks_sha,
        "dependencies": deps,
        "external": artifacts(manifest),
    }


@dataclass
class Item:
    file: str
    path: Path
    kind: str
    size: int
    sha256: str
    urls: list[str]
    profiles: list[str] = field(default_factory=list)

    @property
    def id(self) -> str:
        safe = "".join(c.lower() if c.isalnum() else "-" for c in Path(self.file).stem).strip("-")
        return f"{safe[:52]}-{self.sha256[:12]}"


def unpacked(path: Path) -> int:
    if path.suffix in (".whl", ".zip"):
        with zipfile.ZipFile(path) as z:
            return sum(i.file_size for i in z.infolist())
    if path.name.endswith(".tar.gz"):
        with tarfile.open(path) as t:
            return sum(m.size for m in t if m.isfile())
    return path.stat().st_size


def longest_name(wheels: list[Path]) -> int:
    """Самый длинный путь внутри колёс: установщик заранее проверяет предел Windows."""
    out = 0
    for w in wheels:
        with zipfile.ZipFile(w) as z:
            out = max(out, *(len(n) for n in z.namelist()))
    return out


def zip_files(files: list[tuple[Path, str]], out: Path, compress: bool = True) -> Path:
    out.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED if compress else zipfile.ZIP_STORED) as z:
        for path, name in files:
            safe_relative(name)
            z.write(path, name)
    return out


def split(path: Path, name: str, folder: Path, limit: int) -> list[dict]:
    parts = []
    folder.mkdir(parents=True, exist_ok=True)
    with open(path, "rb") as f:
        while True:
            out, h, size = folder / f"{name}-part{len(parts) + 1:02d}.bin", hashlib.sha256(), 0
            with open(out, "wb") as g:
                while size < limit and (chunk := f.read(min(1 << 20, limit - size))):
                    g.write(chunk)
                    h.update(chunk)
                    size += len(chunk)
            if not size:
                out.unlink()
                return parts
            parts.append({"file": out.name, "size": size, "sha256": h.hexdigest(), "url": ""})


def collect(wheel: Path, docs: Path, names: tuple[str, ...]) -> tuple[dict[str, Item], dict]:
    """Общие файлы и колёса только запрошенных составов."""
    found: dict[str, Item] = {}

    def add(path: Path, kind: str, profiles, urls=(), size=None, digest=None) -> None:
        got = sha256(path)
        if (size, digest) != (None, None) and (path.stat().st_size, got) != (size, digest):
            raise ValueError(f"{path.name}: размер или сумма не те, что в payload.toml")
        item = found.setdefault(got, Item(path.name, path, kind, path.stat().st_size, got, []))
        item.profiles += [p for p in profiles if p not in item.profiles]
        item.urls += [u for u in urls if u not in item.urls]

    for a in artifacts(load_manifest()):
        add(ARTIFACT_CACHE / a["file"], a["kind"], a["profiles"], [a["url"]], a["size"], a["sha256"])
    add(wheel, "wheel", ["common"])
    add(docs, "documentation", ["common"])
    profiles = {}
    for p in names:
        wheels, urls = locks.verify(p), locks.urls(p)
        for w in wheels:
            add(w, "wheel", [p], [urls[w.name]])
        mine = [i for i in found.values() if p in i.profiles or "common" in i.profiles]
        profiles[p] = {"lock": {"file": f"{p}.lock", "sha256": sha256(locks.lock_path(p))}, "wheel_count": len(wheels),
                       "installed_bytes_estimate": sum(unpacked(i.path) for i in mine if i.kind != "prerequisite"),
                       "max_wheel_member_path_chars": longest_name([*wheels, wheel])}
    return found, profiles


def _external_unchanged(item: Item, bases: list[dict]) -> bool:
    for base in bases:
        matched = any(
            e.get("kind") == item.kind
            and e.get("file") == item.file
            and e.get("size") == item.size
            and e.get("sha256") == item.sha256
            for e in base["external"]
        )
        if not matched:
            return False
    return True


def _item_wheel_identity(item: Item) -> tuple[str, str]:
    try:
        return locks.identity(item.path)
    except Exception:
        stem = item.path.stem
        parts = stem.split("-")
        name = re.sub(r"[-_.]+", "-", parts[0]).lower()
        ver = parts[1] if len(parts) > 1 else ""
        return name, ver


def build(version: str, wheel: Path, docs_dir: Path, tools: list[Path], work: Path, variants: list[str], *,
          bases: list[dict] | None = None) -> dict[str, dict]:
    has_updates = any(v in UPDATES for v in variants)
    if has_updates and not bases:
        raise ValueError("для update-cpu/update-cuda необходимо указать базовую версию (--from)")
    m = load_manifest()
    target_py = m["product"]["python_version"]
    if has_updates:
        for base in bases or []:
            if base["python_version"] != target_py:
                raise ValueError(
                    f"версия Python базового релиза {base['version']} ({base['python_version']}) "
                    f"не совпадает с целевой ({target_py}): дельта-обновление невозможно"
                )
    docs = zip_files([(p, p.relative_to(docs_dir).as_posix()) for p in sorted(docs_dir.rglob("*")) if p.is_file()], work / "docs.zip")
    found, profiles = collect(wheel, docs, profiles_for(variants))
    limit, bid = m["release"]["part_limit_bytes"], version_mod.build_id()
    parts: dict[str, list[dict]] = {}

    def ensure_parts(item: Item) -> list[dict]:
        if item.size <= EMBED_LIMIT:
            return []
        if item.id not in parts:
            parts[item.id] = split(item.path, item.id, work / "parts", limit)
        return parts[item.id]

    offline_full = set(profiles_for([v for v in variants if v in FULL]))
    for i in found.values():
        if offline_full and i.size > EMBED_LIMIT and ("common" in i.profiles or offline_full.intersection(i.profiles)):
            ensure_parts(i)

    out = {}
    for v in variants:
        names = VARIANTS[v]
        runtime = zip_files([(p, p.name) for p in tools if p.suffix != ".lock" or p.stem in names], work / v / "runtime-validation.zip")
        runtime_item = Item(runtime.name, runtime, "runtime-tools", runtime.stat().st_size, sha256(runtime), [], ["common"])
        update_base: dict | None = None
        delta_wheel_count: int | None = None

        if v in UPDATES:
            assert bases is not None
            profile = names[0]
            for base in bases:
                if profile not in base["dependencies"] or profile not in base["locks"]:
                    raise ValueError(f"в базовом релизе {base['version']} отсутствует профиль {profile}")
            items: list[Item] = [runtime_item]
            reused_rows: list[dict] = []
            changed_wheels: list[str] = []
            target_pkg_names: set[str] = set()
            for i in found.values():
                if not ("common" in i.profiles or profile in i.profiles):
                    continue
                if i.kind == "python":
                    continue
                if i.path == wheel or i.kind == "documentation":
                    items.append(i)
                    continue
                if i.kind in ("model", "prerequisite"):
                    if _external_unchanged(i, bases):
                        reused_rows.append({
                            "id": i.id,
                            "kind": i.kind,
                            "file": i.file,
                            "size": i.size,
                            "sha256": i.sha256,
                            "sources": [],
                            "profiles": [p for p in i.profiles if p == "common" or p == profile],
                            "full_parts": [],
                            "mirror_parts": [],
                        })
                    else:
                        items.append(i)
                    continue
                if i.kind == "wheel":
                    pkg_name, pkg_ver = _item_wheel_identity(i)
                    target_pkg_names.add(pkg_name)
                    spec_key = f"{pkg_name}=={pkg_ver}"
                    if any(base["dependencies"][profile].get(spec_key) != i.sha256 for base in bases):
                        items.append(i)
                        changed_wheels.append(i.file)
            removed_pkgs: set[str] = set()
            for base in bases:
                for spec_key in base["dependencies"][profile]:
                    pkg_name = re.sub(r"[-_.]+", "-", spec_key.split("==")[0]).lower()
                    if pkg_name not in target_pkg_names:
                        removed_pkgs.add(pkg_name)
            delta_wheel_count = len(changed_wheels)
            update_base = {
                "from_versions": [b["version"] for b in bases],
                "python_version": target_py,
                "profiles": {
                    profile: {
                        "base_lock_sha256s": list(dict.fromkeys(b["locks"][profile] for b in bases)),
                        "changed_wheels": sorted(changed_wheels),
                        "removed_packages": sorted(removed_pkgs),
                    }
                },
                "reused_artifacts": sorted(reused_rows, key=lambda r: r["id"]),
            }
        else:
            items = [i for i in found.values() if "common" in i.profiles or set(i.profiles) & set(names)]
            items.append(runtime_item)

        rows, inside = [], []
        for i in sorted(items, key=lambda i: i.id):
            local = ensure_parts(i) if (v in OFFLINE and i.kind != "runtime-tools") else []
            row = {"id": i.id, "kind": i.kind, "file": i.file, "size": i.size, "sha256": i.sha256, "sources": i.urls if v == "lite" else [],
                   "profiles": [p for p in i.profiles if p == "common" or p in names], "full_parts": local, "mirror_parts": parts.get(i.id, []) if v == "lite" else []}
            embedded = (not i.urls or i.kind == "prerequisite") if v == "lite" else not local
            if embedded:
                row |= {"embedded_bundle": BUNDLE, "embedded_entry": f"{i.id}/{i.file}"}
                inside.append((i.path, row["embedded_entry"]))
            rows.append(row)
        bundle = zip_files(inside, work / f"bundle-{v}.zip", compress=False)
        specs = {}
        tools_size = unpacked(runtime)
        for p in names:
            download = sum(row["size"] for row in rows if "embedded_entry" not in row and not row["full_parts"]
                           and ("common" in row["profiles"] or p in row["profiles"]))
            if v in UPDATES:
                delta_unpacked = sum(unpacked(i.path) for i in items if i.kind != "prerequisite")
                specs[p] = {
                    **profiles[p],
                    "wheel_count": delta_wheel_count,
                    "download_bytes": 0,
                    "installed_bytes_estimate": delta_unpacked,
                }
            else:
                specs[p] = {**profiles[p], "download_bytes": download, "installed_bytes_estimate": profiles[p]["installed_bytes_estimate"] + tools_size}
        data = {"schema_version": 1, "manifest_protocol": 1, "product": "SpinalAtlas", "version": version, "build_id": bid, "distribution_type": v, "architecture": m["product"]["architecture"],
                "python": {"version": m["product"]["python_version"], "abi": m["product"]["python_abi"]}, "release": {"page": m["release"]["page"], "mirror_base": ""},
                "profiles": specs, "artifacts": rows}
        if update_base is not None:
            data["update_base"] = update_base
        manifest = work / f"payload-{v}.json"
        manifest.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
        from_vers = update_base["from_versions"] if update_base is not None else None
        out[v] = {
            "manifest": manifest,
            "bundle": bundle,
            "parts": [work / "parts" / p["file"] for row in rows for p in row["full_parts"]],
            "exe_name": exe_name(v, version, from_vers),
        }
        say(f"{v}: внутри {bundle.stat().st_size / 2**20:.0f} МБ, рядом {sum(p.stat().st_size for p in out[v]['parts']) / 2**30:.1f} ГБ")
        for p, d in specs.items():
            say(f"  {p}: скачать {d['download_bytes'] / 2**30:.2f} ГБ, займёт {d['installed_bytes_estimate'] / 2**30:.2f} ГБ")
    return out
