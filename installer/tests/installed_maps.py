"""Контрольные карты из установленного пакета в новой папке, без лабораторных данных."""
from __future__ import annotations

import argparse
import csv
import json
import os
from pathlib import Path

import numpy as np


def check_positions(centers, output, counts):
    if len(centers) != sum(counts[k] for k in ("assigned", "unassigned", "outside")):
        raise ValueError("изменилось число профилей после отнесения к областям")
    if centers.shape != output.shape or not np.allclose(centers, output, rtol=0, atol=0.06):
        raise ValueError("координаты в итоговой таблице отличаются от центров масок")


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--out", type=Path, required=True, help="новая папка для рисунков, таблиц и отчётов")
    p.add_argument("--both", action="store_true", help="выполнить также Cellpose на всём снимке. На CPU это длительный расчёт")
    args = p.parse_args()
    root = args.out.resolve()
    root.mkdir(parents=True)
    os.environ.update(SPINALATLAS_HOME=str(root), SPINALATLAS_CONFIG=str(root / "config"), SPINALATLAS_LEARN=str(root / "learn"))
    from spinalatlas import __version__, _build
    from spinalatlas.core import io, nets, neurons, synthetic
    from spinalatlas.core.paths import init_workspace
    from spinalatlas.tasks import get
    from spinalatlas.tasks.base import Context

    init_workspace(root)
    evidence = {"version": __version__, "build": _build.info(), "detector": "Cellpose + StarDist" if args.both else "StarDist"}

    def run(kind, folder, **kwargs):
        task = get(kind)
        out = root / folder
        out.mkdir()
        return task.run(task.params(**kwargs), Context(root, out))

    img, _ = synthetic.section("L4_M", "myelin", 3)
    io.imwrite(root / "myelin.png", img)
    missing = run("section.myelin", "unknown", image="myelin.png", um_per_px=4)
    if not missing["refused"] or missing["level"] is not None or not missing.get("reason") or (root / "unknown/labels.tif").exists():
        raise RuntimeError("отсутствие вида не остановило перенос")
    evidence["unknown_species"] = missing
    specimen = {"species": "кошка", "age_group": "unknown"}
    myelin = run("section.myelin", "myelin", specimen=specimen, image="myelin.png", um_per_px=4)
    if myelin["refused"] or myelin["level"] != "L4":
        raise RuntimeError(f"не получена контрольная карта L4: {myelin}")
    evidence["myelin"] = myelin

    img, truth = synthetic.section("L5_M", "neun", 11)
    io.imwrite(root / "neun.png", img)
    if args.both:
        run("cells.segment", "cells", image="neun.png", min_area=4, cellpose_size=20, stardist_size=10)
        with np.load(root / "cells/cells.npz") as masks:
            labels = masks["labels"].astype(np.int32)
    else:
        (root / "cells").mkdir()
        labels = neurons._relabel(nets.stardist(img[..., ::-1], 10, 0.4, nets.find_model("stardist")), 4)
        np.savez_compressed(root / "cells/cells.npz", labels=labels, source=np.ones(int(labels.max()), np.uint8))
    centers, _ = neurons.centers(labels)
    if not 20 <= len(centers) <= 2 * len(truth["neurons"]) or not np.isfinite(centers).all():
        raise ValueError(f"число или координаты найденных профилей вне технических пределов: {len(centers)}")
    # Уровень рисунка задан протоколом. Задача проверки — отнесение автоматически найденных профилей.
    result = run("section.neurons", "neun", specimen=specimen, image="neun.png", um_per_px=4, cells="cells/cells.npz", level_from="L5", level_to="L5")
    if result["refused"] or result["level"] != "L5":
        raise RuntimeError(f"не получена контрольная карта L5: {result}")
    counts = json.loads((root / "neun/result.json").read_text(encoding="utf-8"))
    with (root / "neun/neurons.csv").open(encoding="utf-8-sig", newline="") as f:
        output = np.array([[float(r["x_px"]), float(r["y_px"])] for r in csv.DictReader(f)])
    check_positions(centers, output, counts)
    if not counts["assigned"]:
        raise ValueError("ни один профиль не отнесён к области")
    for folder in ("myelin", "neun"):
        for name in ("contours.geojson", "report.html", "result.json"):
            if not (root / folder / name).stat().st_size:
                raise ValueError(f"пустой файл {folder}/{name}")
    evidence["neun"] = {**result, "known_segment": "L5", "drawn": len(truth["neurons"]),
                        **{k: counts[k] for k in ("assigned", "unassigned", "outside")}}
    io.write_json(root / "map-check.json", evidence)


if __name__ == "__main__":
    main()
