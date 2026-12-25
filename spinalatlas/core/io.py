"""Чтение и запись. В именах файлов есть кириллица, а cv2.imread на Windows её не понимает."""
from __future__ import annotations

import csv
import datetime as dt
import hashlib
import importlib.metadata as md
import json
import platform
import sys
from pathlib import Path

import cv2
import numpy as np
import yaml

from .. import __version__
from .._build import build
from .paths import config_path, resolve, workspace


def utf8_console() -> None:
    """Консоль Windows по умолчанию не печатает кириллицу и знаки вроде «²»."""
    for f in (sys.stdout, sys.stderr):
        if hasattr(f, "reconfigure"):
            f.reconfigure(encoding="utf-8", errors="replace")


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
    h = hashlib.sha256()
    with open(resolve(path), "rb") as f:
        while block := f.read(1 << 20):
            h.update(block)
    return h.hexdigest()


def load_yaml(path: str | Path) -> dict:
    return yaml.safe_load(resolve(path).read_text(encoding="utf-8"))


def load_config(name: str) -> dict:
    return yaml.safe_load(config_path(name).read_text(encoding="utf-8"))


def stamp(run: Path, config: dict) -> Path:
    """Записывает в папку запуска параметры и версии библиотек."""
    run.mkdir(parents=True, exist_ok=True)
    libs = ["numpy", "scipy", "opencv-python-headless", "scikit-image", "shapely"]
    versions = {"python": platform.python_version(), "spinalatlas": __version__, "build": build()}
    for k in libs:
        try:
            versions[k] = md.version(k)
        except md.PackageNotFoundError:
            versions[k] = None
    write_json(run / "versions.json", versions)
    (run / "config.yaml").write_text(yaml.safe_dump(config, allow_unicode=True, sort_keys=False), encoding="utf-8")
    return run


def new_run(name: str, config: dict) -> Path:
    """Новая папка запуска в рабочем пространстве."""
    return stamp(workspace() / "runs" / f"{name}-{dt.datetime.now():%Y%m%d-%H%M%S}", config)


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
