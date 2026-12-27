"""Штатное задание cells.segment с параметрами приложения, локальными весами и проверкой фактического устройства."""
from __future__ import annotations

import argparse
import csv
import importlib.util
import json
import os
import time
from pathlib import Path


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--out", type=Path, required=True, help="новая папка для результатов")
    p.add_argument("--profile", choices=["cpu", "cuda"], required=True)
    p.add_argument("--models", type=Path, required=True, help="папка с локальными весами Cellpose")
    args = p.parse_args()
    root = args.out.resolve()
    root.mkdir(parents=True)
    os.environ.update(SPINALATLAS_HOME=str(root), SPINALATLAS_CONFIG=str(root / "config"), SPINALATLAS_MODELS=str(args.models.resolve()))
    import numpy as np
    import torch

    from spinalatlas import __version__, _build
    from spinalatlas.core import io, nets
    from spinalatlas.core.paths import init_workspace
    from spinalatlas.tasks import get
    from spinalatlas.tasks.base import Context

    init_workspace(root)
    spec = importlib.util.spec_from_file_location("validation", Path(__file__).resolve().parents[1] / "build/runtime_validation.py")
    validation = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(validation)
    tile, centers = validation.sample()
    io.imwrite(root / "images/check.png", tile[..., ::-1])
    model = nets.catalog()["cellpose"]
    if io.sha256(args.models / model["file"]) != model["sha256"]:
        raise ValueError("сумма локальной модели не совпадает с заявленной")
    seen = set()

    def observe(module, inputs):
        if inputs and isinstance(inputs[0], torch.Tensor):
            seen.add((inputs[0].device.type, str(inputs[0].dtype)))

    task = get("cells.segment")
    params = task.params(image="images/check.png")
    out = root / "runs/segment"
    out.mkdir()
    start = time.monotonic()
    hook = torch.nn.modules.module.register_module_forward_pre_hook(observe)
    try:
        result = task.run(params, Context(root, out))
    finally:
        hook.remove()
    if {device for device, _ in seen} != {args.profile}:
        raise RuntimeError(f"вычисления выполнены на {seen}, ожидалось {args.profile}")
    with np.load(out / "cells.npz") as masks:
        stats = validation.predictions(masks["labels"], centers)
    with (out / "cells.csv").open(encoding="utf-8-sig", newline="") as f:
        rows = list(csv.DictReader(f))
    coords = np.array([[float(r["x_px"]), float(r["y_px"])] for r in rows])
    if len(rows) != result["cells"] or len(rows) != stats["count"] or not np.allclose(coords, stats["centers"], rtol=0, atol=0.06):
        raise ValueError("маски, центры или число профилей расходятся")
    receipt = {"version": __version__, "build": _build.info(), "task": task.name, "params": params.model_dump(),
               "seconds": round(time.monotonic() - start, 1), "devices": sorted(seen), "result": result, "predictions": stats}
    (root / "segment-check.json").write_text(json.dumps(receipt, indent=2), encoding="utf-8")
    print(result, sorted(seen), receipt["seconds"])


if __name__ == "__main__":
    main()
