"""Разметка из браузера читается проверками так же, как прежняя таблица."""
import json

import numpy as np

from spinalatlas.core import evalneu
from spinalatlas.core.paths import init_workspace, use_workspace


def test_web_points_equal_table(tmp_path):
    ws = init_workspace(tmp_path)
    tiles = {"A": {"zone": "рог", "xy": [100, 50]}, "B": {"zone": "рог", "xy": [900, 700]}, "C": {"zone": "белое", "xy": [2000, 2000]}}
    rows = [("A", 5, 6, 1), ("A", 599, 0, 0), ("B", 10.5, 20, 1)]
    (ws / "annotations" / "p.csv").write_text("tile,x,y,sure\n" + "\n".join(",".join(map(str, r)) for r in rows), encoding="utf-8-sig")
    points = [{"x": x + tiles[t]["xy"][0], "y": y + tiles[t]["xy"][1], "sure": bool(s)} for t, x, y, s in rows]
    points.append({"x": 1, "y": 1, "sure": True})  # вне участков: в оценку не входит
    (ws / "annotations" / "p.json").write_text(json.dumps({"points": points}), encoding="utf-8")
    with use_workspace(ws):
        a, b = (evalneu.labels({"labels": f"annotations/p.{k}", "tiles": tiles, "size": 600}) for k in ("csv", "json"))
    assert list(a) == list(b) == ["A", "B"]
    for k in a:
        assert np.array_equal(a[k][0], b[k][0]) and np.array_equal(a[k][1], b[k][1])
