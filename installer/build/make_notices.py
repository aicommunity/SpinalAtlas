"""Лицензии всех пакетов, вошедших в установщики: файлы берутся из самих колёс."""
from __future__ import annotations

import html
import shutil
import zipfile
from pathlib import Path

import locks
from common import ROOT, safe_relative


def license_files(names: list[str]) -> list[str]:
    out = []
    for n in names:
        parts = n.split("/")
        if n.endswith("/") or not parts[0].endswith(".dist-info"):
            continue
        if "licenses" in [p.casefold() for p in parts[1:-1]] or parts[-1].casefold().startswith(("license", "licence", "copying", "notice", "copyright")):
            out.append(n)
    return out


def build(docs: Path, profiles: tuple[str, ...]) -> int:
    target = docs / "licenses"
    shutil.rmtree(target, ignore_errors=True)
    target.mkdir(parents=True)
    for n in ("LICENSE", "THIRD_PARTY_NOTICES.md"):
        shutil.copy2(ROOT / n, target / n)
    wheels = {w.name: w for p in profiles for w in locks.verify(p)}
    rows, count = [], 0
    for name, w in sorted(wheels.items(), key=lambda q: q[0].casefold()):
        with zipfile.ZipFile(w) as z:
            files = license_files(z.namelist())
            meta = z.read(next(n for n in z.namelist() if n.endswith(".dist-info/METADATA") and n.count("/") == 1)).decode("utf-8", "replace").split("\n\n")[0]
            links = []
            for f in files:
                rel = Path(name.rsplit("-", 3)[0]) / safe_relative(f.split("/", 1)[1])
                (target / rel).parent.mkdir(parents=True, exist_ok=True)
                (target / rel).write_bytes(z.read(f))
                links.append(f'<a href="{html.escape(rel.as_posix(), quote=True)}">{html.escape(rel.name)}</a>')
                count += 1
        said = next((q.partition(":")[2].strip() for key in ("License-Expression:", "License:") for q in meta.splitlines() if q.startswith(key)), "")
        rows.append(f"<tr><td>{html.escape(name)}</td><td>{html.escape(said[:80])}</td><td>{', '.join(links) or '—'}</td></tr>")
    (target / "index.html").write_text(
        "<!doctype html><html lang='ru'><meta charset='utf-8'><title>Лицензии</title><style>body{font:16px/1.5 'Segoe UI',sans-serif;max-width:1000px;margin:2rem auto;padding:0 1rem}td{padding:.25rem .8rem .25rem 0;vertical-align:top;border-bottom:1px solid #ddd}</style>"
        "<h1>Лицензии</h1><p><a href='../index.html'>Документация</a> · <a href='LICENSE'>SpinalAtlas, MIT</a> · <a href='THIRD_PARTY_NOTICES.md'>Данные, нейросети и перенесённый код</a></p>"
        "<p>Пакеты Python, которые входят в установщики. Не все из них нужны каждому составу.</p><table>" + "".join(rows) + "</table></html>", encoding="utf-8")
    return count
