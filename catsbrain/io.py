"""Чтение и запись. В именах файлов есть кириллица, а cv2.imread на Windows её не понимает."""
from __future__ import annotations

import csv
import datetime as dt
import hashlib
import importlib.metadata as md
import json
import platform
from pathlib import Path

import cv2
import numpy as np
import yaml

ROOT = Path(__file__).resolve().parents[1]


def resolve(path: str | Path) -> Path:
    """Относительные пути считаются от корня проекта."""
    p = Path(path)
    return p if p.is_absolute() else ROOT / p


def imread(path: str | Path, gray: bool = False) -> np.ndarray:
    img = cv2.imdecode(np.fromfile(resolve(path), np.uint8), 0 if gray else 1)
    if img is None:
        raise ValueError(f"не удалось прочитать изображение: {path}")
    return img


def imwrite(path: str | Path, img: np.ndarray) -> None:
    p = resolve(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    ok, buf = cv2.imencode(p.suffix, img)
    if not ok:
        raise ValueError(f"не удалось закодировать изображение: {path}")
    buf.tofile(p)


def sha256(path: str | Path) -> str:
    with open(resolve(path), "rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def load_yaml(path: str | Path) -> dict:
    return yaml.safe_load(resolve(path).read_text(encoding="utf-8"))


def new_run(name: str, config: dict) -> Path:
    """Папка запуска с параметрами и версиями библиотек."""
    run = ROOT / "runs" / f"{name}-{dt.datetime.now():%Y%m%d-%H%M%S}"
    run.mkdir(parents=True)
    libs = ["catsbrain", "numpy", "scipy", "opencv-python-headless", "scikit-image", "shapely", "pymupdf"]
    write_json(run / "versions.json", {"python": platform.python_version(), **{k: md.version(k) for k in libs}})
    (run / "config.yaml").write_text(yaml.safe_dump(config, allow_unicode=True, sort_keys=False), encoding="utf-8")
    return run


def write_json(path: Path, obj) -> None:
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=2), encoding="utf-8")


def build_manifest(config: str | Path, out: str | Path) -> list[dict]:
    """Опись данных. Неизвестные поля остаются пустыми, догадки идут только в note."""
    fields = ["id", "path", "kind", "animal", "stain", "um_per_px", "segment", "origin", "license", "note", "bytes", "sha256"]
    rows = []
    for e in load_yaml(config)["items"]:
        p = resolve(e["path"])
        rows.append({k: e.get(k, "") for k in fields} | {"bytes": p.stat().st_size, "sha256": sha256(p)})
    with open(resolve(out), "w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fields)
        w.writeheader()
        w.writerows(rows)
    return rows
