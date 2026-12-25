"""Имитация поиска нейронов в учебной копии: отвечает за нейросети там, где их нет.

Клетки берутся из рисунка, ошибки нарочные: пять крупных нейронов пропущены, соринки приняты за клетки. Чем дальше диаметр
в параметрах от настоящего, тем хуже результат — как у настоящего поиска. В журнале расчёта сказано, что это имитация.
"""
from __future__ import annotations

import csv
import logging
import threading
import uuid
from pathlib import Path

import cv2
import httpx
import numpy as np

from ..core import io
from ..orchestrator.api import PROTOCOL
from ..orchestrator.secrets import internal_token
from . import samples

log = logging.getLogger("spinalatlas.learn")
NAME = "учебный поиск нейронов"
RIGHT_PX = 12.0  # диаметр средней клетки на учебных снимках NeuN при 2 мкм на пиксель


def missed(truth: dict) -> list[dict]:
    """Пять крупных нейронов справа, которые программа «не заметила»."""
    big = sorted((q for q in truth["neurons"] if q["region"] == "IX" and q["side"] == "right"), key=lambda q: -q["r_um"])
    out: list[dict] = []
    for q in big:  # не вплотную друг к другу: иначе по ним трудно попасть мышью
        if all(np.hypot(q["x"] - p["x"], q["y"] - p["y"]) > 60 for p in out):
            out.append(q)
        if len(out) == 5:
            break
    return out


def find(truth: dict, size: float) -> tuple[np.ndarray, np.ndarray]:
    """Центры (x, y) и радиусы «найденных» клеток."""
    off = max(0.0, abs(np.log(size / RIGHT_PX)) - 0.4)
    rng = np.random.default_rng(int(size * 10))
    lost = {(q["x"], q["y"]) for q in missed(truth)}
    um = truth["um_per_px"]
    rows = [(q["x"], q["y"], max(2.0, q["r_um"] / um)) for q in truth["neurons"] if (q["x"], q["y"]) not in lost and rng.random() > min(0.9, 0.02 + 0.6 * off)]
    rows += [(x, y, 10.0) for x, y in truth.get("specks", [])]
    if off:  # неверный диаметр даёт и лишние клетки: обрывки или слипшиеся пятна
        xs = np.array([[q["x"], q["y"]] for q in truth["neurons"]])
        lo, hi = xs.min(0), xs.max(0)
        rows += [(*rng.uniform(lo, hi), 5.0) for _ in range(int(len(xs) * min(0.5, 0.3 * off)))]
    a = np.array(rows, float).reshape(-1, 3)
    return a[:, :2], a[:, 2]


def write(image: Path, truth: dict, size: float, out: Path) -> dict:
    img = io.imread(image)
    xy, r = find(truth, size)
    lab = np.zeros(img.shape[:2], np.int32)
    for n in np.argsort(-r):  # мелкие поверх крупных, чтобы ни одна клетка не пропала целиком
        cv2.circle(lab, tuple(int(round(v)) for v in xy[n]), max(1, int(r[n])), int(n) + 1, -1)
    ids = np.unique(lab)[1:]
    new = np.zeros(len(r) + 1, np.int32)
    new[ids] = np.arange(1, len(ids) + 1)
    lab = new[lab]
    from ..core.neurons import centers
    c, area = centers(lab)
    np.savez_compressed(out / "cells.npz", labels=lab.astype(np.uint16), source=np.zeros(len(c), np.uint8))
    with open(out / "cells.csv", "w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f, lineterminator="\n")
        w.writerow(["id", "x_px", "y_px", "area_px", "source"])
        w.writerows([i + 1, f"{p[0]:.1f}", f"{p[1]:.1f}", int(s), "cellpose"] for i, (p, s) in enumerate(zip(c, area)))
    view = img.copy()
    for p, s in zip(c, area):
        cv2.circle(view, tuple(int(round(v)) for v in p), int(np.sqrt(s / np.pi)) + 2, (0, 170, 255), 1, cv2.LINE_AA)
    z = min(1, 2400 / max(view.shape[:2]))
    io.imwrite(out / "cells.jpg", cv2.resize(view, None, fx=z, fy=z, interpolation=cv2.INTER_AREA))
    return {"cells": len(c), "from_stardist": 0, "median_area_px": float(np.median(area)), "preview": "cells.jpg"}


class DemoNets(threading.Thread):
    """Вычислитель, который умеет только учебный поиск нейронов."""

    def __init__(self, workspace: Path, orchestrator: str, root: Path):
        super().__init__(daemon=True, name="demo-nets")
        self.ws, self.root, self.id, self.stopping = workspace, root, uuid.uuid4().hex, threading.Event()
        self.http = httpx.Client(base_url=orchestrator, headers={"authorization": f"Bearer {internal_token(workspace)}"}, timeout=30)

    def _post(self, path: str, body: dict):
        r = self.http.post(path, json=body)
        r.raise_for_status()
        return r.json() if r.content else None

    def _truth(self, image: Path) -> dict | None:
        sha = io.sha256(image)
        return next((samples.truth(self.root, n) for n in samples.names() if (self.root / "samples" / n).is_file() and io.sha256(self.root / "samples" / n) == sha), None)

    def run(self) -> None:
        known = False
        while not self.stopping.is_set():
            try:
                if not known:
                    self._post("/worker/register", {"worker_id": self.id, "name": NAME, "host": "эта машина", "caps": ["nets"], "info": {"note": "имитация для курса"}, "remote": False, "protocol": PROTOCOL, "fresh": True})
                    known = True
                got = self._post("/worker/lease", {"worker_id": self.id, "caps": ["nets"], "only": ["cells.segment"], "wait_s": 1})
                if got:
                    self._work(got)
            except httpx.HTTPStatusError as e:
                known = known and e.response.status_code != 404
                self.stopping.wait(1)
            except (httpx.TransportError, OSError) as e:
                log.debug("учебный поиск: %s", e)
                self.stopping.wait(1)

    def _work(self, got: dict) -> None:
        job, base = got["job"], f"/worker/leases/{got['lease_id']}"
        end: dict = {"ok": False, "error": "учебный поиск знает только снимки из курса: свои снимки обрабатывайте в основной программе"}
        try:
            if job["type"] == "cells.segment" and (truth := self._truth(self.ws / job["params"]["image"])) and truth["stain"] == "neun":
                from ..tasks import get
                from ..tasks.base import Context
                from ..tasks.inputs import record
                out, task = Path(got["out"]), get("cells.segment")
                params = task.params.model_validate(job["params"])
                record(task, params, Context(self.ws, out))
                self.http.post(f"{base}/log", params={"offset": 0}, content="Учебная копия: нейросети не запускаются, поиск имитируется на нарисованном снимке.\n".encode())
                end = {"ok": True, "result": write(self.ws / params.image, truth, params.cellpose_size, out)}
        except Exception as e:  # noqa: BLE001  ошибка должна дойти до ученика, а не остановить поток
            log.exception("учебный поиск")
            end = {"ok": False, "error": str(e)[:500]}
        self._post(f"{base}/finish", {**end, "exit_code": 0 if end["ok"] else 1})
