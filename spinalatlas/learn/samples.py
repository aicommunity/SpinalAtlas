"""Учебные снимки. Рисуются при первом обращении, одинаковые на всех машинах."""
from __future__ import annotations

import json
from pathlib import Path

from ..core import io, synthetic

SAMPLES = {
    "training-myelin.png": ("L4_M", "myelin", 3),
    "training-neun.png": ("L5_M", "neun", 11),
}
UM_PER_PX = 4.0


def sample(root: Path, name: str) -> Path:
    position, stain, seed = SAMPLES[name]
    p = root / "samples" / name
    if not p.exists():
        img, truth = synthetic.section(position, stain, seed, UM_PER_PX)
        p.parent.mkdir(parents=True, exist_ok=True)
        io.imwrite(p, img)
        p.with_suffix(".truth.json").write_text(json.dumps(truth), encoding="utf-8")
    return p


def truth(root: Path, name: str) -> dict:
    return json.loads(sample(root, name).with_suffix(".truth.json").read_text(encoding="utf-8"))
