"""Проверка заданий «сделать в системе». Смотрит на состояние сервера с правами самого ученика."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any, Awaitable, Callable

import numpy as np

from ..core import io
from . import samples


@dataclass
class World:
    get: Callable[[str], Awaitable[Any]]  # GET к API; None, если такого нет
    root: Path
    learner: str


def line(ok: bool, good: str, bad: str) -> dict:
    return {"ok": bool(ok), "text": good if ok else bad}


async def _section(w: World, name: str) -> dict | None:
    want = io.sha256(samples.sample(w.root, name))
    return next((s for s in await w.get("/sections") or [] if s["sha256"] == want), None)


async def workspace(w: World) -> list[dict]:
    d = await w.get("/status")
    if d is None:
        return [line(False, "", "Сервер не отвечает. В режиме клиента откройте «Подключения» и добавьте сервер.")]
    q = d.get("queue")
    online = [k for k in (q or {}).get("workers", []) if k["online"]]
    return [line(True, f"Сервер отвечает, версия {d['version']}.", ""),
            line(q is not None, "Очередь заданий работает.", "Очередь недоступна: проверьте, что запущен оркестратор."),
            line(online, f"Вычислителей на связи: {len(online)}.", "Нет ни одного вычислителя на связи.")]


async def upload(w: World) -> list[dict]:
    s = await _section(w, "training-myelin.png")
    if s is None:
        return [line(False, "", "Учебный снимок ещё не загружен. Скачайте training-myelin.png по ссылке в задании и загрузите без изменений.")]
    return [line(True, f"Снимок загружен: «{s['name']}».", ""),
            line(s["stain"] == "myelin", "Окраска указана верно.", "Окраска: на снимке тёмное белое вещество, это миелин."),
            line(s["um_per_px"] == samples.UM_PER_PX, "Масштаб указан верно.", "Масштаб: в задании указано 4 мкм на пиксель."),
            line(not s["animal"] and not s["segment"], "Неизвестное оставлено пустым.", "О животном и сегменте в задании ничего не сказано: эти поля должны быть пустыми.")]


async def _done(w: World, name: str) -> tuple[dict | None, list[dict]]:
    s = await _section(w, name)
    jobs = await w.get(f"/jobs?section={s['id']}&limit=200") if s else []
    return s, [j for j in jobs or [] if j["type"] == "section.myelin" and j["state"] == "done"]


async def queue(w: World) -> list[dict]:
    s, done = await _done(w, "training-myelin.png")
    return [line(s, "Учебный срез найден.", "Сначала загрузите учебный срез: предыдущий урок."),
            line(done, "Карта пластин построена.", "Нет законченного задания «карта пластин» по учебному срезу.")]


async def compare(w: World) -> list[dict]:
    _, done = await _done(w, "training-myelin.png")
    values = sorted({j["params"]["min_agreement"] for j in done})
    return [line(done, "Есть готовая карта пластин.", "Сначала постройте карту пластин учебного среза."),
            line(len(values) > 1, f"Есть расчёты с разным порогом уверенности: {', '.join(map(str, values))}.",
                 "Нужны два расчёта с разным порогом уверенной метки, например 0,7 и 0,95.")]


async def atlas_edit(w: World) -> list[dict]:
    rows = await w.get("/atlas") or []
    mine = [r for r in rows if r["edited"] and r["author"] == w.learner]
    return [line(mine, f"Ваша правка сохранена: {', '.join(r['id'].replace('_', ' ') for r in mine)}. Если она учебная, верните встроенную обводку.",
                 "Вашей сохранённой правки пока нет. Сохраните черновик любой позиции.")]


async def points(w: World) -> list[dict]:
    s = await _section(w, "training-neun.png")
    if s is None:
        return [line(False, "", "Снимок training-neun.png ещё не загружен.")]
    d = await w.get(f"/sections/{s['id']}/points")
    p = np.array([[q["x"], q["y"]] for q in (d or {}).get("points", []) if q["sure"]], float).reshape(-1, 2)
    cells = [q for q in samples.truth(w.root, "training-neun.png")["neurons"] if q["r_um"] > 8]
    c = np.array([[q["x"], q["y"]] for q in cells])
    out = [line(True, f"Снимок загружен: «{s['name']}».", ""), line(len(p) >= 15, f"Уверенных точек: {len(p)}.", f"Нужно не меньше 15 уверенных точек, сейчас {len(p)}.")]
    if len(p):
        dist = np.linalg.norm(p[:, None] - c[None], axis=2)
        near = dist.min(1) <= 8
        out.append(line(near.mean() >= 0.9, f"На клетки попало {near.mean():.0%} точек.", f"На клетки попало только {near.mean():.0%} точек, нужно 90 %. Приблизьте снимок и ставьте точку в центр тела."))
        own = dist.argmin(1)[near]
        out.append(line(len(set(own)) == len(own), "На каждую клетку одна точка.", "На некоторые клетки поставлено по две точки."))
    return out


SYSTEM = {"workspace": workspace, "upload": upload, "queue": queue, "compare": compare, "atlas_edit": atlas_edit, "points": points}
