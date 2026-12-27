"""Проверка установленного приложения вне исходного дерева, без сетевого порта."""
import argparse
import json
import os
import sys
from pathlib import Path


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__)
    for name in ("python", "root", "runtime-manifest", "report"):
        p.add_argument("--" + name, type=Path, required=True)
    a = p.parse_args()
    os.environ.update(SPINALATLAS_LEARN=str(a.root), SPINALATLAS_CONFIG=str(a.root.parent / "config"))
    from fastapi.testclient import TestClient

    import spinalatlas
    from spinalatlas.client.app import create_app

    runtime = a.runtime_manifest.parent.resolve()
    version = json.loads(a.runtime_manifest.read_text(encoding="utf-8-sig"))["product_version"]
    if not a.python.samefile(sys.executable) or not Path(spinalatlas.__file__).resolve().is_relative_to(runtime) or spinalatlas.__version__ != version:
        raise RuntimeError("запущена другая копия SpinalAtlas")
    with TestClient(create_app()) as client:
        pages = {path: client.get(path).status_code for path in ("/api/v1/health", "/learn", "/api/v1/learn")}
    a.report.write_text(json.dumps({"pages": pages, "python": sys.executable, "version": version}, indent=2), encoding="utf-8")
    if set(pages.values()) != {200}:
        raise RuntimeError(str(pages))


if __name__ == "__main__":
    main()
