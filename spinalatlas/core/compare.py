"""Сравнение двух результатов: какие входы различались и как изменились числа."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

# Эти файлы описывают запуск, а не результат
ABOUT = {"versions.json", "config.yaml", "inputs.json"}


def _json(p: Path) -> dict:
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _files(run: Path) -> dict[str, str]:
    return {p.relative_to(run).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(run.rglob("*"))
            if p.is_file() and p.name not in ABOUT and "inputs" not in p.relative_to(run).parts[:-1]}


def _numbers(r: dict) -> dict:
    """Результат без сведений, которых прежние сборки не записывали: атлас, масштаб растра меток, возраст и отдел."""
    return {
        **{k: v for k, v in r.items() if k not in ("atlas", "labels_scale")},
        "level": {k: v for k, v in (r.get("level") or {}).items() if k not in ("age", "zone")},
    }


def _level(r: dict) -> dict:
    q = r.get("level") or {}
    return {"segment": q.get("best_segment"), "refused": q.get("refused"), "mass_within_1": q.get("mass_within_1"), "candidates": list(r.get("candidates") or [])}


def _areas(r: dict) -> dict[str, dict]:
    keep = {"area": ("area", "area_share"), "area_mm2": ("area_mm2",), "neurons": ("neurons",), "density_per_mm2": ("density_per_mm2",)}
    return {(q.get("name") or q.get("region")): {k: next((q[n] for n in names if q.get(n) is not None), None) for k, names in keep.items()} for q in r.get("regions") or []}


def _params(a: dict, b: dict) -> list[dict]:
    p, q = a.get("params") or {}, b.get("params") or {}
    named = set(a.get("files") or {}) | set(b.get("files") or {})
    return [{"what": k, "a": p.get(k), "b": q.get(k)} for k in sorted(set(p) | set(q)) if k not in named and p.get(k) != q.get(k)]


def _inputs(a: dict, b: dict) -> list[str]:
    p, q = a.get("files") or {}, b.get("files") or {}
    return [k for k in sorted(set(p) | set(q)) if (p.get(k) or {}).get("sha256") != (q.get(k) or {}).get("sha256")]


def compare(a: Path, b: Path) -> dict:
    """same — совпали все файлы результата до последнего байта; numbers — совпали все числа."""
    fa, fb = _files(a), _files(b)
    ra, rb = _json(a / "result.json"), _json(b / "result.json")
    ia, ib = _json(a / "inputs.json"), _json(b / "inputs.json")
    va, vb = _json(a / "versions.json"), _json(b / "versions.json")
    complete = bool(ra and rb)
    environment = [{"what": key, "a": va.get(key), "b": vb.get(key)}
                   for key in sorted(set(va) | set(vb)) if va.get(key) != vb.get(key)]
    x, y = _areas(ra), _areas(rb)
    return {"same": complete and fa == fb, "numbers": complete and _numbers(ra) == _numbers(rb),
            "environment": environment, "complete": complete,
            "files": [k for k in sorted(set(fa) | set(fb)) if fa.get(k) != fb.get(k)],
            "level": {"a": _level(ra), "b": _level(rb)}, "sure_share": {"a": ra.get("sure_share"), "b": rb.get("sure_share")},
            "neurons": {"a": ra.get("neurons"), "b": rb.get("neurons")}, "gray_mm2": {"a": ra.get("gray_mm2"), "b": rb.get("gray_mm2")},
            "regions": [{"name": n, "a": x.get(n), "b": y.get(n)} for n in [*x, *(k for k in y if k not in x)]],
            "inputs": _inputs(ia, ib), "params": _params(ia, ib), "program": {"a": ia.get("program"), "b": ib.get("program")}}
