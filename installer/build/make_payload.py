"""Состав установщиков: манифест, встроенный архив и внешние части не больше 512 МБ.

Варианты:
  lite    встроено то, чего нет у издателей (сама программа, документация) и VC Runtime; остальное скачивается
  client  только клиент и курс, всё встроено, интернет не нужен
  full    все составы; мелкое встроено, крупное лежит рядом частями .bin
  full-cpu  автономная установка только для процессора, без колёс CUDA
По make_payload.py из SmarTrain.
"""
from __future__ import annotations

import hashlib
import json
import tarfile
import zipfile
from dataclasses import dataclass, field
from pathlib import Path

import locks
import version as version_mod
from common import ARTIFACT_CACHE, artifacts, load_manifest, safe_relative, say, sha256

EMBED_LIMIT = 150 * 2**20  # файлы крупнее лежат рядом с установщиком
BUNDLE = "lite-payload.zip"  # имя ресурса внутри установщика, см. Setup.csproj
VARIANTS = {"lite": ("client", "cpu", "cuda"), "client": ("client",), "full": ("client", "cpu", "cuda"), "full-cpu": ("cpu",)}
FULL = {"full", "full-cpu"}


def profiles_for(variants: list[str]) -> tuple[str, ...]:
    return tuple(dict.fromkeys(p for variant in variants for p in VARIANTS[variant]))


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


def build(version: str, wheel: Path, docs_dir: Path, tools: list[Path], work: Path, variants: list[str]) -> dict[str, dict]:
    docs = zip_files([(p, p.relative_to(docs_dir).as_posix()) for p in sorted(docs_dir.rglob("*")) if p.is_file()], work / "docs.zip")
    found, profiles = collect(wheel, docs, profiles_for(variants))
    m = load_manifest()
    limit, bid = m["release"]["part_limit_bytes"], version_mod.build_id()
    parts: dict[str, list[dict]] = {}
    offline = set(profiles_for([v for v in variants if v in FULL]))
    for i in found.values():
        if offline and i.size > EMBED_LIMIT and ("common" in i.profiles or offline.intersection(i.profiles)):
            parts[i.id] = split(i.path, i.id, work / "parts", limit)
    out = {}
    for v in variants:
        names = VARIANTS[v]
        items = [i for i in found.values() if "common" in i.profiles or set(i.profiles) & set(names)]
        runtime = zip_files([(p, p.name) for p in tools if p.suffix != ".lock" or p.stem in names], work / v / "runtime-validation.zip")
        items.append(Item(runtime.name, runtime, "runtime-tools", runtime.stat().st_size, sha256(runtime), [], ["common"]))
        rows, inside = [], []
        for i in sorted(items, key=lambda i: i.id):
            local = parts.get(i.id, []) if v in FULL else []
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
            specs[p] = {**profiles[p], "download_bytes": download, "installed_bytes_estimate": profiles[p]["installed_bytes_estimate"] + tools_size}
        data = {"schema_version": 1, "manifest_protocol": 1, "product": "SpinalAtlas", "version": version, "build_id": bid, "distribution_type": v, "architecture": m["product"]["architecture"],
                "python": {"version": m["product"]["python_version"], "abi": m["product"]["python_abi"]}, "release": {"page": m["release"]["page"], "mirror_base": ""},
                "profiles": specs, "artifacts": rows}
        manifest = work / f"payload-{v}.json"
        manifest.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
        out[v] = {"manifest": manifest, "bundle": bundle, "parts": [work / "parts" / p["file"] for row in rows for p in row["full_parts"]]}
        say(f"{v}: внутри {bundle.stat().st_size / 2**20:.0f} МБ, рядом {sum(p.stat().st_size for p in out[v]['parts']) / 2**30:.1f} ГБ")
        for p, d in specs.items():
            say(f"  {p}: скачать {d['download_bytes'] / 2**30:.2f} ГБ, займёт {d['installed_bytes_estimate'] / 2**30:.2f} ГБ")
    return out
