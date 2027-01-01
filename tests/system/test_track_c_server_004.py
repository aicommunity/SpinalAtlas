"""Системные тесты Трека C (0.0.4): сквозной проход age_days через проект, расчёт, stale и архив."""
from __future__ import annotations

import json

from spinalatlas.core import io, synthetic
from tests.system.test_frozen import A, finished, live, ws  # noqa: F401
from tests.system.test_server import upload

# ruff: noqa: F811


def test_project_age_days_propagates_to_myelin_stale_and_archive(live, ws, tmp_path):
    """age_days проекта уходит в расчёт миелина (level.age.age_days), отслеживается в stale и переносится в копии архива."""
    c = live
    p = c.post(f"{A}/projects", json={
        "name": "Котёнок P35", "animal": "K-test", "species": "кошка",
        "age_group": "young", "age_days": 35, "age": "P35",
    }).json()
    assert p["age_days"] == 35

    img_path = tmp_path / "l4_p35.png"
    io.imwrite(img_path, synthetic.section("L4_M", "myelin", seed=5)[0])
    s = upload(c, img_path, stain="myelin", project=p["id"], um_per_px=4.0).json()

    job = finished(c, c.post(f"{A}/sections/{s['id']}/process", json={"pipeline": "myelin", "params": {"candidates": 1}}).json()[0]["id"])
    res = json.loads((ws / "runs" / job["id"] / "result.json").read_text(encoding="utf-8"))
    assert res["level"]["age"]["age_days"] == 35
    assert res["level"]["age"]["group"] == "young"
    assert "research" not in res["level"]  # для котят взрослая v4 отключена
    assert res.get("series_evidence", {}).get("age_days") == 35

    # Свежий сразу после расчёта
    assert c.get(f"{A}/jobs/{job['id']}/inputs").json()["stale"] == []

    # Изменение age_days помечает расчёт устаревшим
    upd = {k: p[k] for k in ("name", "animal", "species", "group", "sex", "age_group", "age_days", "age", "protocol", "note", "stain", "um_per_px", "quarter_turns")}
    upd["age_days"] = 14
    r = c.put(f"{A}/projects/{p['id']}", json=upd)
    assert r.status_code == 200
    stale = c.get(f"{A}/jobs/{job['id']}/inputs").json()["stale"]
    assert any(item["what"] == "age_days" and item["was"] == 35 and item["now"] == 14 for item in stale)

    # Копия архива сохраняет age_days=14
    zbytes = c.get(f"{A}/archive", params={"project": p["id"], "runs": "last"}).content
    imp = c.post(f"{A}/archive", files={"file": ("p35.zip", zbytes, "application/zip")}, data={"mode": "copy", "copy_name": "Котёнок копия"})
    assert imp.status_code == 201, imp.text
    copy_id = imp.json()["projects"][0]["id"]
    copy_proj = c.get(f"{A}/projects/{copy_id}").json()
    assert copy_proj["age_days"] == 14
