"""Калибровка уровня по силуэтам Рекседа с рис. 1c статьи Ляховецкого и др., 2025.

python -m spinalatlas.build.calibration <Lyakhovetskii2025.pdf>
В пакет попадают только полученные числа, рисунок статьи не копируется.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

from ..core import atlas, io, level, lyakhov2025
from ..core.paths import RESOURCES


def main() -> None:
    io.utf8_console()
    ref = {i: level.from_atlas(v) for i, v in atlas.load().items()}
    rex = lyakhov2025.silhouettes(Path(sys.argv[1]).resolve())["rexed1954"]
    cal = level.calibrate([level.from_polygon(p) for p in rex.values()], list(rex), ref, ("iou_shape",))
    out = RESOURCES / "calibration" / "level.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps({"source": "Семь силуэтов L1-L7 атласа Рекседа 1954 с рис. 1c, doi:10.31857/S0869813925060101", "iou_shape": cal},
                              ensure_ascii=False, indent=1), encoding="utf-8")
    print(out, cal["temperature"])


if __name__ == "__main__":
    main()
