"""Проверка разметки нейронов в napari. Запуск на рабочем столе: spinalatlas desktop points D1."""
from __future__ import annotations

import csv

import numpy as np

from ..core import evalneu, io

HELP = """Зелёные — уверенные клетки, голубые — спорные.
Выберите слой, затем Add points или Select points
(Delete удаляет). «Сохранить» меняет только этот фрагмент."""


def setup(viewer, tile: str, config: str = "configs/neurons.yaml") -> dict:
    cfg = io.load_yaml(config)
    if str(cfg["labels"]).endswith(".json"):
        raise SystemExit("эта разметка правится в браузере: Срезы → Разметка нейронов")
    (x, y), n = cfg["tiles"][tile]["xy"], cfg["size"]
    viewer.add_image(io.imread(cfg["image"])[y:y + n, x:x + n, ::-1], name="снимок", rgb=True)
    pts, sure = evalneu.labels(cfg).get(tile, (np.empty((0, 2)), np.empty(0, bool)))
    layers = {k: viewer.add_points(pts[m][:, ::-1], name=t, size=9, face_color=c, ndim=2)
              for k, t, m, c in ((1, "уверенные", sure, "lime"), (0, "спорные", ~sure, "deepskyblue"))}
    return {"tile": tile, "path": cfg["labels"], "layers": layers}


def save(s: dict) -> int:
    path = io.resolve(s["path"])
    with open(path, encoding="utf-8-sig", newline="") as f:
        rows = [r for r in csv.DictReader(f) if r["tile"] != s["tile"]]
    new = [{"tile": s["tile"], "x": round(float(p[1])), "y": round(float(p[0])), "sure": k} for k, v in s["layers"].items() for p in v.data]
    with open(path, "w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, ["tile", "x", "y", "sure"], lineterminator="\n")
        w.writeheader()
        w.writerows(rows + new)
    return len(new)


def build_window(tile: str, show: bool = True):
    import napari
    from magicgui.widgets import Container, Label, PushButton
    viewer = napari.Viewer(title=f"SpinalAtlas: нейроны, {tile}", show=show)
    s = setup(viewer, tile)
    msg, b = Label(value=HELP), PushButton(text="Сохранить")

    def on_save(*_):
        msg.value = f"Сохранено точек: {save(s)}"

    b.changed.connect(on_save)
    viewer.window.add_dock_widget(Container(widgets=[b, msg]), name="разметка", area="right")
    viewer.layers.selection.active = s["layers"][1]
    return viewer, s


def open_window(tile: str) -> None:
    import napari
    keep = build_window(tile)
    napari.run()
    del keep
