"""Страницы атласа 2022 года из PDF в ресурсы пакета.

python -m spinalatlas.build.atlas_pdf <папка с Data_Sheet_*.pdf>
Картинки берутся из PDF без перекодирования.
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

from ..core import atlas, io, lamina
from ..core.paths import RESOURCES


def extract(pdf_dir: Path, out: Path) -> list[dict]:
    import pymupdf
    out.mkdir(parents=True, exist_ok=True)
    index = []
    for f in sorted(pdf_dir.glob("Data_Sheet_*.pdf")):
        doc = pymupdf.open(f)
        for n, page in enumerate(doc):
            m = re.search(r"(Rostral|Middle|Caudal) part of (\w+) segment", " ".join(page.get_text().split()))
            if not m:
                continue
            xref = max(page.get_images(full=True), key=lambda x: x[2] * x[3])[0]
            part = atlas.PARTS[m[1]]
            (out / f"{m[2]}_{part}.jpg").write_bytes(doc.extract_image(xref)["image"])
            index.append({"id": f"{m[2]}_{part}", "segment": m[2], "part": part, "page": n, "file": f.name})
    index.sort(key=lambda r: (atlas.SEGMENTS.index(r["segment"]), "RMC".index(r["part"])))
    for r in index:
        r["sha256"] = io.sha256(out / f"{r['id']}.jpg")
    (out / "index.json").write_text(json.dumps(index, ensure_ascii=False, indent=1), encoding="utf-8")
    return index


def main() -> None:
    io.utf8_console()
    root = RESOURCES / "atlas"
    print("страниц:", len(extract(Path(sys.argv[1]), root / "plates")))
    for r in atlas.build(root):
        if r["flags"]:
            print(" ", r["id"], ", ".join(r["flags"]))
    for pid, problems in lamina.rebuild(root).items():
        if problems:
            print("  области", pid, "; ".join(problems))


if __name__ == "__main__":
    main()
