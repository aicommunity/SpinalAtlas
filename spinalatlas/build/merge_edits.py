"""Переносит правки атласа из рабочего пространства во встроенный атлас: python -m spinalatlas.build.merge_edits [позиция ...]"""
from __future__ import annotations

import json
import sys

from ..core import atlas, io, lamina
from ..core.paths import RESOURCES, resolve


def main() -> None:
    io.utf8_console()
    root, at = RESOURCES / "atlas", atlas.load()
    for p in sorted(resolve("atlas_edits").glob("*.json")):
        if sys.argv[1:] and p.stem not in sys.argv[1:]:
            continue
        (root / "edits" / p.name).write_text(p.read_text(encoding="utf-8"), encoding="utf-8")
        e = json.loads(p.read_text(encoding="utf-8"))
        problems = lamina.save(p.stem, at[p.stem], e["lines"], [(n, tuple(xy)) for n, xy in e["labels"]], e["status"], e["virtual"], {k: v for k, v in e.items() if k in ("author", "updated_at")}, root)
        print(p.stem, "; ".join(problems) or "без замечаний")


if __name__ == "__main__":
    main()
