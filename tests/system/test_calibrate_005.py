"""Системные тесты Step 2 (0.0.5): POST /sections/{sid}/calibrate (быстрый и резервный пути)."""
from __future__ import annotations

import json
import uuid

import cv2
import numpy as np

from spinalatlas.core import io
from spinalatlas.tasks.inputs import FILE
from tests.system.test_frozen import A, live, ws  # noqa: F811, F401
from tests.system.test_server import upload

# ruff: noqa: F811


def _seed_cells_job(ws_path, section: dict, labels: np.ndarray, *, with_dark: bool, dark_mean=None, dark_scale=None) -> str:
    """Создаёт завершённую задачу cells.segment в очереди и записывает cells.npz + inputs.json."""
    import sqlite3
    import time

    job_id = uuid.uuid4().hex[:12]
    params = {
        "image": section["image"],
        "um_per_px": section["um_per_px"],
        "cellpose_size": 45,
        "cellpose_prob": 0.0,
        "stardist_size": 30,
        "stardist_prob": 0.4,
        "min_dark": 0.0,
        "overlap": 0.2,
        "min_area": 40,
        "split_merged": False,
        "specimen": {
            "uid": section["uid"],
            "sha256": section["sha256"],
            "stain": section["stain"],
        },
    }
    now = time.time()
    db = sqlite3.connect(ws_path / "state" / "queue.sqlite", timeout=15)
    try:
        seq = (db.execute("SELECT COALESCE(MAX(seq), 0) FROM jobs").fetchone()[0] or 0) + 1
        db.execute(
            "INSERT INTO jobs (id, seq, type, title, params, needs, local_only, priority, state, depends_on, section, created_by, created_at, started_at, finished_at, attempt, max_attempts, timeout_s, progress, stage, result, extra) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                job_id,
                seq,
                "cells.segment",
                "Поиск нейронов",
                json.dumps(params, ensure_ascii=False),
                json.dumps(["nets"]),
                0,
                0,
                "done",
                "[]",
                section["id"],
                "tester",
                now,
                now,
                now,
                1,
                1,
                3600,
                1.0,
                "Готово",
                json.dumps({"cells": int(labels.max()), "from_stardist": 0}, ensure_ascii=False),
                "{}",
            ),
        )
        db.commit()
    finally:
        db.close()

    run_dir = ws_path / "runs" / job_id
    run_dir.mkdir(parents=True, exist_ok=True)
    source = np.zeros(int(labels.max()), dtype=int)
    if with_dark:
        np.savez_compressed(
            run_dir / "cells.npz",
            labels=labels,
            source=source,
            dark_mean=np.asarray(dark_mean, dtype=np.float32),
            dark_scale=np.float32(dark_scale),
        )
    else:
        np.savez_compressed(run_dir / "cells.npz", labels=labels, source=source)

    inputs_doc = {
        "type": "cells.segment",
        "params": params,
        "files": {
            "image": {"path": section["image"], "sha256": section["sha256"]},
        },
        "resources": {},
        "age_source": "none",
    }
    (run_dir / FILE).write_text(json.dumps(inputs_doc, ensure_ascii=False), encoding="utf-8")
    return job_id


def test_calibrate_endpoint_fast_and_legacy_fallback(live, ws, tmp_path):
    c = live
    p = c.post(f"{A}/projects", json={"name": "NeuN Calib", "animal": "K1", "species": "кошка", "age_group": "adult"}).json()

    h, w = 240, 260
    img = np.full((h, w, 3), 220, np.uint8)
    lab = np.zeros((h, w), np.int32)
    true_pts = [(50, 60), (120, 60), (190, 60)]
    for idx, (cx, cy) in enumerate(true_pts, start=1):
        cv2.circle(lab, (cx, cy), 10, idx, -1)
        cv2.circle(img, (cx, cy), 10, (50, 50, 50), -1)
    # 2 ложных светлых крупных пятна + 1 мелкая тёмная точка
    for idx, (cx, cy) in enumerate([(60, 150), (130, 150)], start=4):
        cv2.circle(lab, (cx, cy), 10, idx, -1)
        cv2.circle(img, (cx, cy), 10, (210, 210, 210), -1)
    cv2.circle(lab, (200, 150), 4, 6, -1)
    cv2.circle(img, (200, 150), 4, (50, 50, 50), -1)

    img_path = tmp_path / "calib_neun.png"
    io.imwrite(img_path, img)
    s = upload(c, img_path, stain="neun", project=p["id"], um_per_px=2.0).json()

    # Без контрольных участков -> 409
    assert c.post(f"{A}/sections/{s['id']}/calibrate", json={}).status_code == 409

    # Сохраняем контрольную разметку
    r_ctrl = c.put(
        f"{A}/sections/{s['id']}/control",
        json={
            "areas": [{"name": "У1", "x": 10, "y": 10, "width": 230, "height": 200}],
            "points": [{"x": x, "y": y, "sure": True} for x, y in true_pts],
            "base": 0,
        },
    )
    assert r_ctrl.status_code == 200, r_ctrl.text

    # Без завершённого cells.segment -> 409
    assert c.post(f"{A}/sections/{s['id']}/calibrate", json={}).status_code == 409

    # 1) Новый cells.npz с dark_mean/dark_scale
    job_fast = _seed_cells_job(
        ws, s, lab, with_dark=True, dark_mean=[165, 165, 165, 8, 8, 165], dark_scale=165.0,
    )
    r_fast = c.post(f"{A}/sections/{s['id']}/calibrate", json={"job": job_fast})
    assert r_fast.status_code == 200, r_fast.text
    d_fast = r_fast.json()
    assert d_fast["job"] == job_fast
    assert d_fast["improved"] is True
    assert d_fast["current"]["f1"] < 0.7
    assert d_fast["best"]["f1"] == 1.0
    assert d_fast["best"]["min_dark"] >= 0.05
    assert d_fast["best"]["min_area"] >= 60
    assert d_fast["base_cells"]["cellpose_size"] == 45

    # 2) Старый cells.npz без dark_mean (резервный путь по снимку)
    job_old = _seed_cells_job(ws, s, lab, with_dark=False)
    r_old = c.post(f"{A}/sections/{s['id']}/calibrate", json={"job": job_old})
    assert r_old.status_code == 200, r_old.text
    d_old = r_old.json()
    assert d_old["has_darkness"] is True
    assert d_old["improved"] is True
    assert d_old["best"]["f1"] == 1.0

    # 3) Пересчёт с подобранными порогами и split_merged ставится в очередь корректно
    r_proc = c.post(
        f"{A}/sections/{s['id']}/process",
        json={
            "pipeline": "neurons",
            "params": {},
            "cells": {
                **d_fast["base_cells"],
                "min_dark": d_fast["best"]["min_dark"],
                "min_area": d_fast["best"]["min_area"],
                "split_merged": True,
            },
        },
    )
    assert r_proc.status_code == 201, r_proc.text
    jobs = r_proc.json()
    assert jobs[0]["type"] == "cells.segment"
    assert jobs[0]["params"]["min_dark"] == d_fast["best"]["min_dark"]
    assert jobs[0]["params"]["min_area"] == d_fast["best"]["min_area"]
    assert jobs[0]["params"]["split_merged"] is True
