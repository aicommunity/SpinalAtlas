"""Проверка только что установленной программы: пакеты, данные, расчёт, для полной системы ещё и нейросети. Пишет отчёт JSON.

Установщик переключается на новую версию, только если всё прошло.
"""
from __future__ import annotations

import argparse
import json
import os
import platform
import struct
import sys
import tempfile
import time
import traceback
from importlib import metadata
from pathlib import Path


def locked(path: Path) -> dict[str, str]:
    rows = [r.partition(" --hash=")[0].partition("==") for r in path.read_text(encoding="utf-8").splitlines() if r and not r.startswith("#")]
    return {name: version for name, _, version in rows}


def python_build() -> str:
    if sys.version_info[:2] != (3, 13) or platform.python_implementation() != "CPython" or struct.calcsize("P") != 8:
        raise RuntimeError(f"нужен CPython 3.13 x64, а это {sys.version}")
    return sys.version.split()[0]


def versions(lock: Path, manifest: dict) -> str:
    want = {**locked(lock), "spinalatlas": manifest["product_version"]}
    bad = [f"{n}: {metadata.version(n)} вместо {v}" for n, v in want.items() if metadata.version(n) != v]
    if bad:
        raise RuntimeError("; ".join(bad))
    return f"пакетов {len(want)}"


def data() -> str:
    from spinalatlas.core import atlas, regions
    from spinalatlas.learn import catalog
    n, units = sum(bool(regions.load(i)) for i in atlas.load()), len(catalog.load()["units"])
    if n != 84:
        raise RuntimeError(f"в атласе {n} позиций из 84")
    return f"атлас 84 позиции, уроков {units}"


def pages(profile: str) -> str:
    """Страницы и API отвечают, без открытия порта."""
    from fastapi.testclient import TestClient
    if profile == "client":
        from spinalatlas.client.app import create_app
        app = create_app()
    else:
        from spinalatlas.core.paths import workspace
        from spinalatlas.server.app import create_app
        from spinalatlas.service.settings import Settings
        app = create_app(workspace(), Settings())
    with TestClient(app) as c:
        for url in ("/api/v1/health", "/", "/api/v1/learn"):
            r = c.get(url)
            if r.status_code != 200:
                raise RuntimeError(f"{url}: {r.status_code}")
    return "интерфейс и курс отвечают"


def section() -> str:
    """Полный расчёт по нарисованному срезу с известным ответом."""
    from spinalatlas.core.paths import workspace
    from spinalatlas.learn.judge import predict
    got = predict("L4_M", 3, workspace())["best_segment"]
    if got != "L4":
        raise RuntimeError(f"уровень {got} вместо L4")
    from spinalatlas.core import outline_net, synthetic
    if outline_net.find(synthetic.section("L4_M", "myelin", 3)[0]) is None:
        raise RuntimeError("сеть, проверяющая контур, не нашла нарисованный срез")
    return "расчёт среза верен"


def nets(profile: str) -> str:
    import numpy as np
    import torch

    from spinalatlas.core import nets, synthetic
    from spinalatlas.tasks import get
    if profile == "cuda" and not torch.cuda.is_available():
        raise RuntimeError("PyTorch не видит видеокарту")
    img = synthetic.section("L5_M", "neun", 11)[0]
    h, w = img.shape[:2]
    tile = np.ascontiguousarray(img[h // 2 - 128:h // 2 + 128, w // 4 - 128:w // 4 + 128, ::-1])
    q = get("cells.segment").params(image="images/check.png")
    a = int(nets.stardist(tile, q.stardist_size, q.stardist_prob, nets.find_model("stardist")).max())
    weights = nets.find_model("cellpose")
    if profile == "cpu":  # расчёт большой сети на процессоре занял бы минуты: проверяем, что она загружается
        from cellpose import models
        models.CellposeModel(gpu=False, pretrained_model=str(weights))
        return f"процессор, StarDist {a}, Cellpose загружается"
    b = int(nets.cellpose(tile, q.cellpose_size, q.cellpose_prob, weights).max())
    return f"{torch.cuda.get_device_name(0)}, StarDist {a}, Cellpose {b}"


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--profile", choices=("client", "cpu", "cuda"), required=True)
    p.add_argument("--lock", type=Path, required=True)
    p.add_argument("--manifest", type=Path, required=True)
    p.add_argument("--output", type=Path)
    a = p.parse_args()
    manifest = json.loads(a.manifest.read_text(encoding="utf-8"))
    checks = []

    def check(name, action):
        t = time.monotonic()
        try:
            row = {"name": name, "ok": True, "detail": action()}
        except Exception as e:
            row = {"name": name, "ok": False, "detail": f"{type(e).__name__}: {e}", "traceback": traceback.format_exc(limit=8)}
        checks.append({**row, "seconds": round(time.monotonic() - t, 1)})
        print(("+ " if row["ok"] else "- ") + f"{name}: {row['detail']}", flush=True)

    with tempfile.TemporaryDirectory(prefix="spinalatlas-check-", ignore_cleanup_errors=True) as t:
        os.environ.update(SPINALATLAS_HOME=str(Path(t) / "ws"), SPINALATLAS_LEARN=str(Path(t) / "learn"), SPINALATLAS_CONFIG=str(Path(t) / "config"))
        check("Python", python_build)
        check("версии пакетов", lambda: versions(a.lock, manifest))
        from spinalatlas.core.paths import init_workspace
        init_workspace()
        check("данные", data)
        check("страницы", lambda: pages(a.profile))
        check("расчёт", section)
        if a.profile != "client":
            check("нейросети", lambda: nets(a.profile))
    report = {"ok": all(c["ok"] for c in checks), "profile": a.profile, "platform": platform.platform(), "checks": checks}
    if a.output:
        a.output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
