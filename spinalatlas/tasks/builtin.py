"""Встроенные типы задач. Сами расчёты — в spinalatlas.core, здесь только их параметры и файлы."""
from __future__ import annotations

import time
from pathlib import Path
from typing import Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, model_validator
from pydantic.json_schema import SkipJsonSchema

from ..core.segments import SEGMENTS, about, allowed
from .base import Context, Task, register

NEUN_NOTES = [
    "Границы пластин перенесены из атласа по форме бабочки, на снимке они не подтверждены. На панелях атласа такой перенос с соседней позиции "
    "давал 90,78 % верных крупных областей (порог 90 % выполнен) и 81,71 % верных пластин или ядер (без порога). Это 8 280 назначений на NeuN L3–L6 одного атласа.",
    "Возрастная поправка для миелина к NeuN не применяется. Качество переноса на другое животное не установлено.",
    "Обводка пластин в атласе черновая, пока её не проверил человек.",
    "NeuN слабо окрашивает нейроны ядра Кларка (CN) и пограничные клетки, их число может быть занижено.",
    "Это число профилей на одном срезе, а не число нейронов в объёме ткани.",
]
LEVEL_NOTE = ("Проверка на другой кошке (3D-модель Harnie): по одиночному срезу ответ в пределах одного сегмента верен в 55 % сечений, "
              "в утолщениях в 73 %. По этой же кошке подобрано, как проценты соответствуют правде, поэтому на вашем животном они могут быть другими.")


AGE_NOTES = {  # возраст меняет расчёт, поэтому и проверка у него своя
    "adult": ("Проверка с указанным возрастом, по одиночному срезу, ответ в пределах одного сегмента. Утолщения: на двух взрослых кошках набора SPARC верно 66 сечений из 70 (94 %), "
              "в утолщениях модели Harnie 75 %, на всех уровнях Harnie 57 %. На этих же 152 сечениях настраивали метод."),
    "young": ("Для котят сегмент проверен на четырёх животных, по одному срезу. Верный или соседний сегмент: 14 дней — 92 % (без возраста 45 %), 21 день — 79 % (35 %), 35 дней — 68 % (69 %), "
              "1 день — 3 из 7. L5 и L6 часто определяются на сегмент ниже. В проверенных сериях получили 89–100 % верных ответов, кроме однодневных."),
}
CONTOUR = "checked"  # чем искать контуры, если в задании это не сказано
MEASURE = "iou_stretch"  # как сравнивается форма, если в задании это не сказано
MAP_VERSION = 2
RESEARCH_VERSION = 4


class Params(BaseModel):
    model_config = ConfigDict(extra="forbid")


Segment = Literal[tuple(SEGMENTS)]


class ImageParams(Params):
    # Заполняет сервер. У прежних расчётов и автономных заданий этой записи нет.
    specimen: Optional[dict] = None


class LevelParams(ImageParams):
    # Внутренний параметр. Только точный повтор старых входов сохраняет прежний расчёт (None для 0.0.1, 1 для 0.0.2).
    map_version: SkipJsonSchema[Optional[Literal[1, 2]]] = MAP_VERSION
    name: str = Field("срез", title="Название", max_length=120)
    image: str = Field(..., title="Снимок", description="Путь внутри рабочего пространства", json_schema_extra={"format": "workspace-path"})
    um_per_px: Optional[float] = Field(None, gt=0, title="Масштаб, мкм/пиксель", description="Оставьте пустым, если неизвестен")
    candidates: int = Field(3, ge=1, le=9, title="Сколько вариантов уровня сравнивать", description="Уровень — место среза вдоль мозга: сегмент и его часть, например «L4, каудальная»")
    min_agreement: float = Field(0.7, gt=0.3, le=1, title="Порог уверенной метки", description="Доля веса вариантов, согласных о пластине")
    fraction_log_sd: float = Field(0.6, gt=0, le=2, title="Разброс доли серого вещества", description="Чем больше, тем слабее доля влияет на сегмент. 0,6 — разброс между девятью животными. Действует, когда возраст не указан")
    measure: Optional[Literal["iou_stretch", "iou_shape"]] = Field(None, title="Как сравнивать форму с атласом", description="iou_stretch — форма атласа подгоняется под пропорции животного; iou_shape — прежний способ, без подгонки. Пусто — iou_stretch")
    min_mass: float = Field(0.5, ge=0, le=1, title="Порог отказа", description="Отказ, если на лучший сегмент и двух соседей приходится меньше")
    note: str = Field("", title="Примечание в отчёт", max_length=2000)
    level_from: Optional[Segment] = Field(None, title="Сегмент от", description="Если сегмент известен из протокола. Остальные сегменты не рассматриваются")
    level_to: Optional[Segment] = Field(None, title="Сегмент до")
    position: Optional[str] = Field(None, title="Вариант уровня", description="Уровень — сегмент и его часть, например «L4, каудальная». По этой позиции атласа строится карта. Пусто — выбирает программа")

    @model_validator(mode="after")
    def _in_atlas(self):
        allowed(about()["positions"], self.level().get("limit"), self.position)
        return self

    def level(self) -> dict:
        ends = [s for s in (self.level_from, self.level_to) if s]
        limit = {"limit": [ends[0], ends[-1]]} if ends else {}
        return {"fraction_log_sd": self.fraction_log_sd, "min_mass": self.min_mass, "measure": self.measure or MEASURE, "validation": LEVEL_NOTE, **limit}


def _atlas_edits(ws: Path) -> list[str]:
    """Правки атласа влияют на результат, поэтому уходят вместе с задачей."""
    return [p.relative_to(ws).as_posix() for p in sorted((ws / "atlas_edits" / "regions").glob("*.geojson"))]


GRAY = dict(title="Контур серого вещества", description="Обводка человеком. Без неё контур ищется автоматически", json_schema_extra={"format": "workspace-path"})
ATLAS = dict(title="Правки атласа", description="Снимок правок на момент постановки. Без него берутся правки, действующие при запуске", json_schema_extra={"format": "workspace-path"})
TURNS = dict(ge=0, le=3, title="Повороты на 90° против часовой стрелки", description="Чтобы дорсальная сторона оказалась сверху")


class MyelinParams(LevelParams):
    # Exact replay retains the historical algorithm, including None without research.
    research_version: SkipJsonSchema[Optional[int]] = Field(RESEARCH_VERSION, strict=True, ge=1, le=RESEARCH_VERSION)
    gray: Optional[str] = Field(None, **GRAY)
    atlas: Optional[str] = Field(None, **ATLAS)
    quarter_turns: int = Field(0, **TURNS)
    age_group: Optional[Literal["adult", "young"]] = Field(None, title="Возраст животного", description="adult — взрослое, young — детёныш, у кошки примерно до полугода: "
                                                           "белого вещества у него меньше, чем в атласе взрослой кошки. Пусто — неизвестен, тогда доля серого вещества учитывается слабее")
    age_days: Optional[int] = Field(None, ge=0, le=7300, title="Возраст, дней (P)", description="Точный постнатальный возраст (0 = P0, 14 = P14, 35 = P35). Уточняет кривую соотношения серого и белого вещества")
    contour: Optional[Literal["checked", "net", "rules"]] = Field(None, title="Чем искать контуры", description="rules — порогами яркости; checked — ими же, а нейросеть проверяет ответ и заменяет его, если бабочки не вышло; "
                                                                 "net — нейросетью, а пороги проверяют её. Пусто — checked")

    def level(self) -> dict:
        eff_group = self.age_group or (("adult" if self.age_days >= 180 else "young") if self.age_days is not None else "")
        extra = {"age_days": self.age_days} if self.age_days is not None else {}
        return {**super().level(), "age": eff_group, **extra, "validation": AGE_NOTES.get(eff_group, LEVEL_NOTE)}


def _said(res: dict) -> dict:
    """Для списков: ограничен ли сегмент человеком и не лежит ли срез набок."""
    limit, zone = res["level"].get("limit"), res["level"].get("zone")
    return ({"reason": res["reason"]} if res.get("reason") else {}) | ({"limit": limit} if limit else {}) | ({"zone": zone["name"]} if zone else {}) | {k: res[k] for k in ("position", "turn_hint") if k in res}


def run_myelin(p: MyelinParams, ctx: Context) -> dict:
    from ..core import pipeline
    r = pipeline.run_config({"id": p.name, "specimen": p.specimen, "map_version": p.map_version, "image": str(ctx.path(p.image)), "stain": "myelin", "um_per_px": p.um_per_px,
                             "research_version": p.research_version,
                             "gray": str(ctx.path(p.gray)) if p.gray else None, "atlas": str(ctx.path(p.atlas)) if p.atlas else None, "quarter_turns": p.quarter_turns, "level": p.level(),
                             "candidates": p.candidates, "min_agreement": p.min_agreement, "position": p.position, "note": p.note, "name_atlas": True, "contour": p.contour or CONTOUR}, ctx.out, ctx.say)
    print(r["text"])
    lev = r["result"]["level"]
    return {"report": "report.html", "text": r["text"], "level": lev["best_segment"], "refused": lev["refused"], "sure_share": r["result"]["sure_share"],
            **({"research": lev["research"]} if "research" in lev else {}), **_said(r["result"])}


class NeuronParams(LevelParams):
    research_version: SkipJsonSchema[Optional[int]] = Field(RESEARCH_VERSION, strict=True, ge=4, le=RESEARCH_VERSION)
    cells: Optional[str] = Field(None, title="Найденные нейроны", description="Файл cells.npz задачи «Поиск нейронов»", json_schema_extra={"format": "workspace-path"})
    points: Optional[str] = Field(None, title="Разметка нейронов", description="Нейроны, отмеченные человеком. Заменяют найденные программой", json_schema_extra={"format": "workspace-path"})
    gray: Optional[str] = Field(None, **GRAY)
    atlas: Optional[str] = Field(None, **ATLAS)
    quarter_turns: int = Field(0, **TURNS)

    @model_validator(mode="after")
    def _one_source(self):
        if bool(self.cells) == bool(self.points):
            raise ValueError("нужен один источник нейронов: cells или points")
        return self


def run_neurons(p: NeuronParams, ctx: Context) -> dict:
    from ..core import pipeline
    notes = [*NEUN_NOTES, *([p.note] if p.note else [])]
    if not p.um_per_px:
        notes.append("Масштаб снимка неизвестен, размеры в микрометрах не приводятся.")
    r = pipeline.run_config({"id": p.name, "specimen": p.specimen, "map_version": p.map_version, "research_version": p.research_version, "image": str(ctx.path(p.image)), "stain": "neun", "um_per_px": p.um_per_px,
                             "cells": str(ctx.path(p.cells)) if p.cells else None, "points": str(ctx.path(p.points)) if p.points else None,
                             "gray": str(ctx.path(p.gray)) if p.gray else None, "atlas": str(ctx.path(p.atlas)) if p.atlas else None, "quarter_turns": p.quarter_turns, "level": p.level(),
                             "candidates": p.candidates, "min_agreement": p.min_agreement, "position": p.position, "notes": notes, "name_atlas": True}, ctx.out, ctx.say)
    print(r["text"])
    q = r["result"]
    return {"report": "report.html", "text": r["text"], "level": q["level"]["best_segment"], "refused": q["level"]["refused"],
            "neurons": q["neurons"], "inside": q["inside"], "sure_share": q["sure_share"],
            **({"research": q["level"]["research"]} if "research" in q["level"] else {}), **_said(q)}


FILE = {"format": "workspace-path"}


class BorderParams(ImageParams):
    map_version: SkipJsonSchema[Optional[Literal[1, 2]]] = MAP_VERSION
    name: str = Field("срез", title="Название", max_length=120)
    image: str = Field(..., title="Снимок", json_schema_extra=FILE)
    um_per_px: Optional[float] = Field(None, gt=0, title="Масштаб, мкм/пиксель")
    quarter_turns: int = Field(0, **TURNS)
    min_agreement: float = Field(0.7, gt=0.3, le=1, title="Порог уверенной метки")
    base: str = Field(..., title="Исходный расчёт", pattern=r"^[a-z0-9]{1,32}$")
    geometry: str = Field(..., title="Карта исходного расчёта", json_schema_extra=FILE)
    numbers: str = Field(..., title="Числа исходного расчёта", json_schema_extra=FILE)
    neurons: Optional[str] = Field(None, title="Нейроны исходного расчёта", json_schema_extra=FILE)
    borders: str = Field(..., title="Границы, проведённые человеком", json_schema_extra=FILE)


def run_borders(p: BorderParams, ctx: Context) -> dict:
    from ..core import io, section_edit
    files = {k: str(ctx.path(getattr(p, k))) if getattr(p, k) else None for k in ("image", "geometry", "numbers", "neurons", "borders")}
    cfg = {"id": p.name, "map_version": p.map_version, "um_per_px": p.um_per_px, "quarter_turns": p.quarter_turns, "min_agreement": p.min_agreement, "base": p.base, **files}
    r = section_edit.run(cfg, io.stamp(ctx.out, cfg), ctx.say)
    print(r["text"])
    q = r["result"]
    return {"report": "report.html", "text": r["text"], "level": q["level"]["best_segment"], "refused": q["level"]["refused"], "sure_share": q["sure_share"], "manual_share": q["manual"]["share"],
            **({"neurons": q["neurons"], "inside": q["inside"]} if p.neurons else {}),
            **({"research": q["level"]["research"]} if "research" in q["level"] else {}), **_said(q)}


class CellParams(ImageParams):
    image: str = Field(..., title="Снимок", json_schema_extra={"format": "workspace-path"})
    um_per_px: Optional[float] = Field(None, gt=0, title="Масштаб, мкм/пиксель")
    cellpose_size: float = Field(45, gt=4, le=300, title="Диаметр клетки для Cellpose, пиксели")
    cellpose_size_um: Optional[float] = Field(None, gt=2, le=200, title="Диаметр клетки Cellpose, мкм", description="При известном масштабе пересчитывается в пиксели")
    cellpose_prob: float = Field(0.0, ge=-6, le=6, title="Порог Cellpose")
    stardist_size: float = Field(30, gt=4, le=300, title="Диаметр клетки для StarDist, пиксели")
    stardist_size_um: Optional[float] = Field(None, gt=2, le=200, title="Диаметр клетки StarDist, мкм", description="При известном масштабе пересчитывается в пиксели")
    stardist_prob: float = Field(0.4, gt=0, lt=1, title="Порог StarDist")
    min_dark: float = Field(0.0, ge=0, le=1, title="Темнота клетки, добавленной StarDist", description="Доля от контраста снимка")
    overlap: float = Field(0.2, ge=0, le=1, title="Допустимое перекрытие с клетками Cellpose")
    min_area: int = Field(60, ge=1, title="Наименьшая площадь клетки, пиксели")
    min_area_um2: Optional[float] = Field(None, gt=1, le=50000, title="Наименьшая площадь клетки, мкм²", description="При известном масштабе пересчитывается в пиксели")
    split_merged: bool = Field(False, title="Разделять слипшиеся клетки по StarDist", description="Заменяет слипшийся объект Cellpose на отдельные ядра StarDist. Полезно в плотных скоплениях мелких клеток; крупные мотонейроны могут дробиться")


def run_cells(p: CellParams, ctx: Context) -> dict:
    from ..core import nets
    return nets.segment_file(ctx.path(p.image), ctx.out, p.model_dump(exclude={"image", "specimen"}), ctx.say)


CheckName = Literal["atlas", "register", "assign", "stage0", "lyakhov2025", "harnie", "neurons", "nets", "combined"]


class CheckParams(Params):
    check: CheckName = Field(..., title="Проверка")


def run_check(p: CheckParams, ctx: Context) -> dict:
    from ..core import evals
    if not evals.available(p.check):
        raise FileNotFoundError(f"для этой проверки нужно: {evals.CHECKS[p.check].needs}; положите настройку configs/{p.check}.yaml в рабочее пространство")
    ctx.say(0.05, evals.CHECKS[p.check].title)
    r = evals.run_check(p.check, ctx.out)
    print(evals.text(r))
    return {"check": p.check, "failed": r["failed"], "limits": r["limits"]}


class RebuildParams(Params):
    pass


def run_rebuild(p: RebuildParams, ctx: Context) -> dict:
    from ..core import lamina
    ctx.say(0.1, "Пересборка областей")
    problems = {k: v for k, v in lamina.rebuild().items() if v}
    for k, v in problems.items():
        print(k, "; ".join(v))
    return {"problems": problems}


class SelftestParams(Params):
    seconds: float = Field(3, ge=0, le=600, title="Сколько секунд работать")
    fail: bool = Field(False, title="Завершиться ошибкой")
    text: str = Field("", title="Текст в файл результата", max_length=1000)
    copy_input: Optional[str] = Field(None, title="Файл рабочего пространства, который нужно прочитать", json_schema_extra={"format": "workspace-path"})


def run_selftest(p: SelftestParams, ctx: Context) -> dict:
    end, start = time.monotonic() + p.seconds, time.monotonic()
    n = 0
    while (left := end - time.monotonic()) > 0:
        ctx.say(1 - left / p.seconds, f"Шаг {n}")
        print("шаг", n, flush=True)
        n += 1
        time.sleep(min(left, 0.25))
    if p.fail:
        raise RuntimeError("проверочная ошибка по запросу")
    data = ctx.path(p.copy_input).read_bytes() if p.copy_input else b""
    (ctx.out / "out.txt").write_text(p.text or "готово", encoding="utf-8")
    return {"steps": n, "seconds": round(time.monotonic() - start, 2), "input_bytes": len(data)}


register(Task("section.myelin", "Карта пластин по миелину", "Контуры среза, сегмент, пластины и ядра на снимке с окраской миелина", MyelinParams, run_myelin,
              inputs=lambda p, ws: [p.image, *([p.gray] if p.gray else []), *([p.atlas] if p.atlas else _atlas_edits(ws))], keep_inputs=True))
register(Task("cells.segment", "Поиск нейронов", "Cellpose и StarDist на снимке NeuN. На видеокарте около минуты, без неё — десятки минут", CellParams, run_cells,
              inputs=lambda p, ws: [p.image], needs=("nets",), keep_inputs=True))
register(Task("section.neurons", "Нейроны по пластинам", "Сегмент, пластины и таблица нейронов на снимке NeuN", NeuronParams, run_neurons,
              inputs=lambda p, ws: [p.image, *(q for q in (p.cells, p.points, p.gray) if q), *([p.atlas] if p.atlas else _atlas_edits(ws))], keep_inputs=True))
register(Task("section.borders", "Карта с правкой границ", "Области, площади и нейроны по границам, которые человек передвинул на срезе", BorderParams, run_borders,
              inputs=lambda p, ws: [p.image, p.geometry, p.numbers, p.borders, *([p.neurons] if p.neurons else [])], keep_inputs=True))
register(Task("check.run", "Проверка качества", "Повторяет проверку и сравнивает показатели с заданными пределами", CheckParams, run_check, remote=False, max_attempts=1))
register(Task("atlas.rebuild", "Пересборка правок атласа", "Заново собирает области из линий, сохранённых пользователями", RebuildParams, run_rebuild, remote=False, hidden=True))
register(Task("system.selftest", "Самопроверка", "Ничего не считает: показывает, что очередь и вычислитель работают", SelftestParams, run_selftest,
              inputs=lambda p, ws: [p.copy_input] if p.copy_input else [], hidden=True))
