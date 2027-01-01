"""Проверка только что установленной программы: пакеты, данные, расчёт, для полной системы ещё и нейросети. Пишет отчёт JSON.

Установщик переключается на новую версию, только если всё прошло.
"""
from __future__ import annotations

import argparse
import json
import os
import platform
import struct
import subprocess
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


def versions(lock: Path, manifest: dict, removed: list[str] | None = None) -> str:
    want = {**locked(lock), "spinalatlas": manifest["product_version"]}
    bad = [f"{n}: {metadata.version(n)} вместо {v}" for n, v in want.items() if metadata.version(n) != v]
    if removed:
        still = []
        for pkg in removed:
            try:
                ver = metadata.version(pkg)
                still.append(f"{pkg}=={ver} не удалён")
            except metadata.PackageNotFoundError:
                pass
        bad.extend(still)
    if bad:
        raise RuntimeError("; ".join(bad))
    return f"пакетов {len(want)}" + (f", удалено {len(removed)}" if removed else "")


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


def predictions(labels, centers) -> dict:
    """Грубая проверка вывода на рисунке, не оценка точности для лабораторных данных."""
    import numpy as np
    labels = np.asarray(labels)
    if labels.shape != (256, 256) or not np.issubdtype(labels.dtype, np.integer) or labels.min() < 0:
        raise RuntimeError("ожидалась карта меток 256 × 256")
    ids = np.unique(labels[labels > 0])
    if not 1 <= len(ids) <= 2 * len(centers):
        raise RuntimeError(f"найдено {len(ids)} клеток, ожидалось от 1 до {2 * len(centers)}")
    found = np.array([np.argwhere(labels == i).mean(axis=0)[::-1] for i in ids])
    if np.linalg.norm(found[:, None, :] - centers, axis=-1).min() > 12:
        raise RuntimeError("ни один центр не попал в окрестность нарисованной клетки")
    return {"count": len(ids), "centers": found.round(2).tolist(), "expected": len(centers)}


def sample():
    import cv2

    from spinalatlas.core import synthetic
    image, truth = synthetic.section("L5_M", "neun", 11)
    # 4 мкм/пиксель → 1 мкм/пиксель. Размеры клеток в этом фрагменте близки к 20 пикселям.
    x, y = 600, 840
    tile = cv2.resize(image[y:y + 64, x:x + 64, ::-1], (256, 256), interpolation=cv2.INTER_CUBIC)
    centers = [[4 * (p["x"] - x) + 1.5, 4 * (p["y"] - y) + 1.5] for p in truth["neurons"]
               if x <= p["x"] < x + 64 and y <= p["y"] < y + 64]
    return tile, centers


def check_networks(profile, check):
    import torch
    from cellpose import models

    from spinalatlas.core import nets
    from spinalatlas.tasks import get
    tile, centers = sample()
    q = get("cells.segment").params(image="images/check.png")
    check("расчёт StarDist", lambda: {"device": "cpu", "diameter": q.stardist_size,
                                      **predictions(nets.stardist(tile, q.stardist_size, q.stardist_prob, nets.find_model("stardist")), centers)})
    model = None

    def load():
        nonlocal model
        if profile == "cuda" and not torch.cuda.is_available():
            raise RuntimeError("PyTorch не видит видеокарту")
        model = models.CellposeModel(gpu=profile == "cuda", pretrained_model=str(nets.find_model("cellpose")))
        parameter = next(model.net.parameters())
        device = parameter.device
        if device.type != profile:
            raise RuntimeError(f"Cellpose загружена на {device} вместо {profile}")
        return {"device": str(device), "dtype": str(parameter.dtype), "hardware": torch.cuda.get_device_name(device) if profile == "cuda" else "CPU"}

    def infer():
        labels = model.eval(tile, diameter=q.cellpose_size, cellprob_threshold=q.cellpose_prob, batch_size=4)[0]
        return {"device": str(next(model.net.parameters()).device), "diameter": q.cellpose_size, **predictions(labels, centers)}

    if check("загрузка Cellpose", load):
        check("расчёт Cellpose", infer)


def scripts_check(old_runtime: Path | None) -> str:
    """Проверяет консольную команду spinalatlas.exe и отсутствие устаревших ссылок в Scripts/."""
    exe_dir = Path(sys.executable).resolve().parent
    scripts_dir = exe_dir if exe_dir.name.lower() == "scripts" else exe_dir / "Scripts"
    cli = scripts_dir / "spinalatlas.exe"
    if not cli.is_file():
        raise RuntimeError(f"не найдена команда {cli}")
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith("PYTHON")}
    res = subprocess.run([str(cli), "--help"], capture_output=True, text=True, encoding="utf-8", errors="replace", env=env, timeout=60)
    if res.returncode != 0:
        raise RuntimeError(f"spinalatlas.exe --help завершился с кодом {res.returncode}: {res.stderr[:200]}")
    if old_runtime is not None:
        tools_dir = Path(__file__).resolve().parent
        if str(tools_dir) not in sys.path:
            sys.path.insert(0, str(tools_dir))
        import relocate_runtime  # type: ignore[import-not-found]
        venv_dir = exe_dir.parent if exe_dir.name.lower() == "scripts" else None
        stale = relocate_runtime.find_stale_references(scripts_dir, str(old_runtime), venv_dir)
        if stale:
            raise RuntimeError("в Scripts остались ссылки на прежний runtime: " + ", ".join(stale))
    return "spinalatlas.exe работает"


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--profile", choices=("client", "cpu", "cuda"), required=True)
    p.add_argument("--lock", type=Path, required=True)
    p.add_argument("--manifest", type=Path, required=True)
    p.add_argument("--old-runtime", type=Path)
    p.add_argument("--removed", default="", help="Удалённые пакеты (через запятую), которых не должно остаться")
    p.add_argument("--output", type=Path)
    a = p.parse_args()
    manifest = json.loads(a.manifest.read_text(encoding="utf-8"))
    removed_pkgs = [x.strip() for x in a.removed.split(",") if x.strip()]
    checks = []

    def check(name, action):
        t = time.monotonic()
        try:
            row = {"name": name, "ok": True, "detail": action()}
        except Exception as e:
            row = {"name": name, "ok": False, "detail": f"{type(e).__name__}: {e}", "traceback": traceback.format_exc(limit=8)}
        checks.append({**row, "seconds": round(time.monotonic() - t, 1)})
        print(("+ " if row["ok"] else "- ") + f"{name}: {row['detail']}", flush=True)
        return row["ok"]

    with tempfile.TemporaryDirectory(prefix="spinalatlas-check-", ignore_cleanup_errors=True) as t:
        os.environ.update(SPINALATLAS_HOME=str(Path(t) / "ws"), SPINALATLAS_LEARN=str(Path(t) / "learn"), SPINALATLAS_CONFIG=str(Path(t) / "config"))
        check("Python", python_build)
        check("версии пакетов", lambda: versions(a.lock, manifest, removed_pkgs))
        check("команда spinalatlas", lambda: scripts_check(a.old_runtime))
        from spinalatlas.core.paths import init_workspace
        init_workspace()
        check("данные", data)
        check("страницы", lambda: pages(a.profile))
        check("расчёт", section)
        if a.profile != "client":
            check("подготовка проверки нейросетей", lambda: check_networks(a.profile, check))
    report = {"ok": all(c["ok"] for c in checks), "profile": a.profile, "platform": platform.platform(), "checks": checks}
    if a.output:
        a.output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
