"""Системные тесты Step 5 (0.0.4): подсчёт нейронов по мышечным пулам (50 % ядро / 90 % зона), CSV и учёт quarter_turns."""
from __future__ import annotations

import csv
import io as stdio
import json

from spinalatlas.core import io, synthetic
from spinalatlas.server.sources import pool_table, pool_table_csv
from tests.system.test_frozen import A, finished, live, ws  # noqa: F811, F401
from tests.system.test_server import upload

# ruff: noqa: F811


def _synth_pool_source(pos: str) -> bytes:
    """Синтетический источник мышечных пулов в координатах атласа (мм, одна половина, начало в канале)."""
    doc = {
        "format": "spinalatlas-source",
        "schema": 1,
        "id": "test-pools",
        "title": "Тестовые пулы мышц",
        "source": "Синтетический тест",
        "rights": "CC0",
        "about": "Синтетический источник для автотеста",
        "check": "",
        "species": "кошка",
        "latin": "Felis catus",
        "age": "adult",
        "atlas": "veshchitskii2022",
        "units": "mm",
        "groups": {
            "I": {"title": "Сгибатели", "color": "#d9534f"},
            "II": {"title": "Разгибатели", "color": "#337ab7"},
        },
        "muscles": {"soleus": "Камбаловидная", "ta": "Передняя большеберцовая"},
        "positions": {
            pos: {
                "groups": [
                    {"group": "I", "cells": 10, "rings": [[[0.3, -0.8], [1.1, -0.8], [1.1, -0.1], [0.3, -0.1]]]},
                    {"group": "II", "cells": 8, "rings": [[[0.5, -0.9], [1.3, -0.9], [1.3, -0.2], [0.5, -0.2]]]},
                ],
                "pools": [
                    {
                        "muscle": "soleus", "group": "I", "cells": 10, "chance": 0.9, "at": [0.7, -0.45],
                        "rings": [[[0.4, -0.7], [0.95, -0.7], [0.95, -0.2], [0.4, -0.2]]],
                        "wide": [[[0.2, -0.9], [1.2, -0.9], [1.2, -0.05], [0.2, -0.05]]],
                    },
                    {
                        "muscle": "ta", "group": "II", "cells": 8, "chance": 0.6, "at": [0.85, -0.5],
                        "rings": [[[0.6, -0.8], [1.15, -0.8], [1.15, -0.3], [0.6, -0.3]]],
                        "wide": [[[0.4, -0.95], [1.3, -0.95], [1.3, -0.15], [0.4, -0.15]]],
                    },
                ],
            },
        },
    }
    return json.dumps(doc, ensure_ascii=False).encode("utf-8")


def test_pool_table_counts_with_rotation(tmp_path):
    """pool_table корректно поворачивает координаты neurons.csv (quarter_turns) и считает 50 % ядро и 90 % зону."""
    # Снимок 200x100, поворот на 1 четверть против часовой: (x, y) -> (y, 200 - 1 - x) -> новый размер 100x200
    csv_path = tmp_path / "neurons.csv"
    with open(csv_path, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, ["id", "x_px", "y_px", "side", "region", "assignment"])
        w.writeheader()
        # (x=150, y=30) после 1 поворота -> (30, 49) — внутри core левого пула
        w.writerow({"id": 1, "x_px": 150, "y_px": 30, "side": "left", "region": "IX", "assignment": "assigned"})
        # (x=140, y=15) после 1 поворота -> (15, 59) — только в wide (не в core) левого пула
        w.writerow({"id": 2, "x_px": 140, "y_px": 15, "side": "left", "region": "IX", "assignment": "assigned"})
        # (x=150, y=75) после 1 поворота -> (75, 49) — внутри core правого пула
        w.writerow({"id": 3, "x_px": 150, "y_px": 75, "side": "right", "region": "IX", "assignment": "assigned"})
        # (x=10, y=10) вне серого вещества
        w.writerow({"id": 4, "x_px": 10, "y_px": 10, "side": "left", "region": "", "assignment": "outside"})

    overlay = {
        "sources": [{"id": "s1", "title": "Тест", "source": "Ref", "groups": {"I": {"title": "Группа 1", "color": "#ff0000"}}}],
        "levels": {
            "L5_M": {
                "s1": {
                    "pools": [
                        {
                            "side": "left", "muscle": "m1", "title": "Мышца 1", "group": "I", "color": "#ff0000", "chance": 0.8,
                            "rings": [[[20, 40], [40, 40], [40, 60], [20, 60]]],
                            "wide": [[[10, 35], [45, 35], [45, 65], [10, 65]]],
                        },
                        {
                            "side": "right", "muscle": "m1", "title": "Мышца 1", "group": "I", "color": "#ff0000", "chance": 0.8,
                            "rings": [[[65, 40], [85, 40], [85, 60], [65, 60]]],
                            "wide": [[[60, 35], [90, 35], [90, 65], [60, 65]]],
                        },
                    ],
                },
            },
        },
    }
    tbl = pool_table(csv_path, overlay, "L5_M", turns=1, width=200, height=100)
    assert tbl["has_neurons"] is True
    assert tbl["total_neurons"] == 4
    assert tbl["inside_gray"] == 3
    p = tbl["sources"][0]["pools"][0]
    assert (p["core_left"], p["core_right"], p["core_total"]) == (1, 1, 2)
    assert (p["wide_left"], p["wide_right"], p["wide_total"]) == (2, 1, 3)

    csv_text = pool_table_csv(tbl)
    assert csv_text.startswith("\ufeff")
    rows = list(csv.DictReader(stdio.StringIO(csv_text.lstrip("\ufeff"))))
    assert len(rows) == 1
    assert rows[0]["muscle"] == "m1"
    assert rows[0]["core_total"] == "2" and rows[0]["wide_total"] == "3"


def test_motor_pools_api_json_and_csv_on_neun_job(live, ws, tmp_path):
    """Эндпоинт /jobs/{id}/sources/pools возвращает JSON и CSV по загруженному источнику пулов + встроенному ChAT."""
    c = live
    p = c.post(f"{A}/projects", json={"name": "NeuN Пулы", "animal": "N1", "species": "кошка", "age_group": "adult"}).json()
    img, truth = synthetic.section("L5_M", "neun", seed=7, um_per_px=4.0)
    img_path = tmp_path / "l5_neun.png"
    io.imwrite(img_path, img)
    s = upload(c, img_path, stain="neun", project=p["id"], um_per_px=4.0).json()

    # Сохраняем синтетические нейроны как ручную разметку points
    pts = [{"x": float(q["x"]), "y": float(q["y"]), "sure": True} for q in truth["neurons"]]
    r_pts = c.put(f"{A}/sections/{s['id']}/points", json={"points": pts, "base": 0})
    assert r_pts.status_code == 200, r_pts.text

    # Загружаем тестовый источник мышечных пулов для L5_M
    r_src = c.post(f"{A}/sources", files={"file": ("test-pools.json", _synth_pool_source("L5_M"), "application/json")})
    assert r_src.status_code == 201, r_src.text

    # Запускаем расчёт NeuN по отмеченным точкам с привязкой к L5_M
    job = finished(
        c,
        c.post(f"{A}/sections/{s['id']}/process", json={
            "pipeline": "neurons-from-points",
            "params": {"position": "L5_M", "candidates": 1},
        }).json()[0]["id"],
    )

    # Проверяем JSON-ответ по пулам
    r_json = c.get(f"{A}/jobs/{job['id']}/sources/pools", params={"variant": "L5_M"})
    assert r_json.status_code == 200, r_json.text
    data = r_json.json()
    assert data["variant"] == "L5_M"
    assert data["has_neurons"] is True
    assert data["inside_gray"] > 0
    src_ids = {src["id"] for src in data["sources"]}
    assert "test-pools" in src_ids
    tp = next(src for src in data["sources"] if src["id"] == "test-pools")
    assert len(tp["pools"]) == 2
    assert all(row["wide_total"] >= row["core_total"] for row in tp["pools"])

    # Проверяем CSV-выгрузку
    r_csv = c.get(f"{A}/jobs/{job['id']}/sources/pools", params={"variant": "L5_M", "format": "csv"})
    assert r_csv.status_code == 200
    assert "text/csv" in r_csv.headers["content-type"]
    text = r_csv.content.decode("utf-8-sig")
    assert "soleus" in text and "Камбаловидная" in text

    # Неизвестный вариант даёт 422
    assert c.get(f"{A}/jobs/{job['id']}/sources/pools", params={"variant": "C1_R"}).status_code == 422
