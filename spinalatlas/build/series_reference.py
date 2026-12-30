"""Детерминированная сборка эталонной таблицы и продольных кривых для `core/sequence.py` (`resources/sequence/model_v2.json`).

python -m spinalatlas.build.series_reference [--check]
Строит сглаженные лог-кривые площадей белого и серого вещества, границы сегментов в мм
и региональные априоры продольного масштаба из `resources/sequence/reference.csv`.
Исходные файлы `reference.csv`, `atlas.npz`, `secondary.npz` не изменяются (сохраняется повтор 0.0.2).
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import sys
from pathlib import Path

import numpy as np

from ..core.paths import RESOURCES
from ..core.segments import CAT

ROOT = RESOURCES / "sequence"
REF_CSV = ROOT / "reference.csv"
OUT = ROOT / "model_v2.json"


def build(ref_csv: Path = REF_CSV, out: Path | None = OUT) -> dict:
    raw_bytes = ref_csv.read_bytes().replace(b"\r\n", b"\n")
    ref_sha = hashlib.sha256(raw_bytes).hexdigest()
    with ref_csv.open(encoding="utf-8-sig") as f:
        rows = list(csv.DictReader(f, delimiter=";"))
    if tuple(dict.fromkeys(r["level"] for r in rows)) != tuple(CAT):
        raise ValueError("Нарушен порядок сегментов в reference.csv")

    lengths = np.array([next(float(r["full_mm"]) for r in rows if r["level"] == seg) for seg in CAT])
    edges = np.r_[0.0, lengths.cumsum()]
    centers = 0.5 * (edges[:-1] + edges[1:])

    # Координата s_mm в reference.csv убывает каудально (0 .. -L); переводим в каудальную координату z >= 0 (мм от C1)
    z_raw = -np.array([float(r["s_mm"]) for r in rows])
    order = np.argsort(z_raw)
    z = z_raw[order]
    white = np.array([float(r["white"]) for r in rows])[order]
    gray = np.array([float(r["gray"]) for r in rows])[order]
    white_sd = np.array([float(r["white_sd"]) for r in rows])[order]
    gray_sd = np.array([float(r["gray_sd"]) for r in rows])[order]

    y = np.log(np.column_stack([white, gray]))
    cv = np.column_stack([white_sd / white, gray_sd / gray])
    mid = (z[1:-1] - z[:-2]) / np.maximum(z[2:] - z[:-2], 1e-6)
    resid = np.zeros_like(y)
    resid[1:-1] = y[1:-1] - y[:-2] * (1.0 - mid[:, None]) - y[2:] * mid[:, None]
    quality = 1.0 / (1.0 + (cv / 0.12) ** 2 + (resid / np.array([0.11, 0.20])) ** 4)

    # Сглаженные лог-кривые на сетке 1.0 мм вдоль всего спинного мозга (0..L)
    grid_mm = np.arange(0.0, float(np.ceil(edges[-1])) + 0.01, 1.0)
    kernel = np.exp(-0.5 * ((grid_mm[:, None] - z[None, :]) / 4.0) ** 2)
    curves = (kernel @ (quality * y)) / np.maximum(kernel @ quality, 1e-9)

    # Посегментные медианы log(white) и log(gray)
    lv = np.array([CAT.index(r["level"]) for r in rows])[order]
    seg_white = [round(float(np.median(y[lv == k, 0])), 5) for k in range(len(CAT))]
    seg_gray = [round(float(np.median(y[lv == k, 1])), 5) for k in range(len(CAT))]

    artifact = {
        "schema": 1,
        "reference_sha256": ref_sha,
        "levels": list(CAT),
        "lengths_mm": [round(float(v), 4) for v in lengths],
        "edges_mm": [round(float(v), 4) for v in edges],
        "centers_mm": [round(float(v), 4) for v in centers],
        "grid_mm": [round(float(v), 2) for v in grid_mm],
        "log_white_curve": [round(float(v), 5) for v in curves[:, 0]],
        "log_gray_curve": [round(float(v), 5) for v in curves[:, 1]],
        "seg_log_white": seg_white,
        "seg_log_gray": seg_gray,
        # Региональные априоры разброса продольного масштаба (утолщения и грудной отдел могут растягиваться с разным фактором)
        "region_scale_sd": {"C": 0.14, "T": 0.18, "L": 0.15, "S": 0.18, "Co": 0.22},
    }
    if out is not None:
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(artifact, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
    return artifact


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true")
    parser.add_argument("--out", type=Path, default=OUT)
    args = parser.parse_args()
    built = build(REF_CSV, None if args.check else args.out)
    if args.check:
        if not args.out.is_file():
            sys.exit(f"файл не найден: {args.out}")
        saved = json.loads(args.out.read_text(encoding="utf-8"))
        if saved != built:
            sys.exit("model_v2.json расходится с reference.csv: запустите python -m spinalatlas.build.series_reference")
        print("OK:", args.out, "total_mm:", built["edges_mm"][-1])
    else:
        print("Записано:", args.out, "total_mm:", built["edges_mm"][-1])


if __name__ == "__main__":
    main()
