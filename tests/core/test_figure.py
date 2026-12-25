"""Рисунок для статьи и оценка поиска нейронов на своих участках."""
import xml.etree.ElementTree as ET

import numpy as np
import pytest

from spinalatlas.core import figure, neurons

NS = {"s": "http://www.w3.org/2000/svg"}


def drawn(**kw):
    sq = lambda x, y, a: [[x, y], [x + a, y], [x + a, y + a], [x, y + a]]
    m = {"candidates": [{"id": "L4_M"}], "regions": {"L4_M": [{"name": "VII", "rings": [sq(100, 100, 400), sq(200, 200, 50)], "at": [350, 350]}, {"name": "CN", "rings": [sq(200, 200, 50)], "at": [225, 225]}]},
         "gray": [sq(100, 100, 400)], "cord": [sq(20, 20, 560)], "hand": [[[100, 300], [500, 300]]], "um_per_px": 4.0, "level": {"best_segment": "L4", "refused": False},
         "names": [{"name": "VII", "color": "#d8d2c4", "title": ""}, {"name": "CN", "color": "#8c5a2b", "title": "ядро Кларка"}, {"name": "IX", "color": "#c0392b", "title": ""}],
         "neurons": [{"at": [150, 150], "region": "VII", "sure": True}, {"at": [225, 225], "region": "CN", "sure": False}]} | kw.pop("m", {})
    svg = figure.build(m, np.full((600, 600, 3), 200, np.uint8), "0.0.1", **kw)
    return ET.fromstring(svg), svg


def part(root, i):
    return root.find(f".//*[@id='{i}']")


def test_figure_has_everything_a_paper_needs():
    root, svg = drawn(width_mm=85)
    assert root.get("width") == "85mm" and part(root, "regions") is not None and len(part(root, "regions")) == 2
    words = " ".join(root.itertext())
    assert "Veshchitskii et al., 2022" in words and "CC BY 4.0" in words and "Уровень L4" in words and "ядро Кларка" in words and "граница проведена вручную" in words and "метка неуверенная" in words
    size = [float(v) for v in root.get("viewBox").split()]
    for g in part(root, "legend").findall("s:g", NS):  # подписи не выходят за край рисунка
        x = float(g.get("transform").split("(")[1].split(",")[0]) + float(g.find("s:text", NS).get("x"))
        assert x + 0.6 * float(part(root, "legend").get("font-size")) * len(g.find("s:text", NS).text) <= size[0] + size[2] + 1
    assert "IX" not in [t.text for t in part(root, "legend").iter() if t.text]  # в легенде только то, что есть на карте


def test_scale_bar_length_is_right():
    root, _ = drawn()
    line = part(root, "scale").find("s:rect", NS)
    um = int(part(root, "scale").find("s:text", NS).text.split()[0])
    assert float(line.get("width")) * 4.0 == pytest.approx(um, abs=0.5)
    assert part(drawn(m={"um_per_px": None})[0], "scale") is None  # масштаб неизвестен — линейки нет


def test_figure_in_english_with_the_level_of_the_person():
    root, _ = drawn(lang="en", level="L5", photo=False, cells=False)
    words = " ".join(root.itertext())
    assert "Level L5" in words and "µm" in words and "ядро" not in words and root.find("s:image", NS) is None and part(root, "neurons") is None


def test_score_on_marked_areas():
    area = {"name": "A", "x": 100, "y": 100, "width": 100, "height": 100}
    mark = [{"x": 120, "y": 120, "sure": True}, {"x": 150, "y": 150, "sure": True}, {"x": 180, "y": 180, "sure": False}, {"x": 101, "y": 130, "sure": True}, {"x": 500, "y": 500, "sure": True}]
    found = np.array([[122, 121], [181, 181], [170, 110], [97, 130], [400, 400]], float)  # верно, на спорной, лишняя, верно у самого края, вне участка
    r = neurons.by_areas(found, mark, [area])
    assert {k: r["total"][k] for k in ("tp", "fp", "fn")} == {"tp": 2, "fp": 1, "fn": 1}
    assert r["missed"] == [[150, 150]] and r["extra"] == [[170, 110]] and r["total"]["f1"] == pytest.approx(2 / 3)
    assert neurons.by_areas(np.zeros((0, 2)), mark, [area])["total"]["recall"] == 0
