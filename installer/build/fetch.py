"""Внешние файлы из payload.toml: скачать, если их нет в кэше, и сверить размер и сумму."""
from __future__ import annotations

import os
import shutil
from pathlib import Path
from urllib.request import Request, urlopen

from common import ARTIFACT_CACHE, artifacts, load_manifest, say, sha256


def fetch(item: dict) -> Path:
    path = ARTIFACT_CACHE / item["file"]

    def good(p: Path) -> bool:
        return p.is_file() and p.stat().st_size == item["size"] and sha256(p) == item["sha256"]
    if good(path):
        return path
    ARTIFACT_CACHE.mkdir(parents=True, exist_ok=True)
    say(f"загрузка {item['file']}, {item['size'] / 2**20:.0f} МБ")
    part = path.with_name(path.name + ".part")
    with urlopen(Request(item["url"], headers={"User-Agent": "installer-build"}), timeout=120) as r, open(part, "wb") as f:
        shutil.copyfileobj(r, f, 1 << 20)
    if not good(part):
        part.unlink()
        raise RuntimeError(f"{item['file']}: скачанный файл не тот, что в payload.toml")
    os.replace(part, path)
    return path


def main() -> None:
    for item in artifacts(load_manifest()):
        fetch(item)


if __name__ == "__main__":
    main()
