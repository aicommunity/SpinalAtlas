"""Проверка заданий с кодом: python -m spinalatlas.learn.judge <урок> <папка>. Печатает JSON со списком замечаний.

Идёт отдельным процессом на машине ученика: ошибка или вечный цикл в его программе не заденут сервер.
"""
from __future__ import annotations

import importlib.util
import json
import math
import sys
import tempfile
import traceback
from pathlib import Path

import numpy as np

from ..core import atlas, io, pipeline, segment, synthetic
from ..core.paths import init_workspace, use_workspace

LEVEL = {"fraction_log_sd": 0.25, "min_mass": 0.5}


def line(ok, good, bad):
    return {"ok": bool(ok), "text": good if ok else bad}


def load(folder: Path, name: str):
    spec = importlib.util.spec_from_file_location(f"learner_{name}", folder / f"{name}.py")
    m = importlib.util.module_from_spec(spec)
    sys.path.insert(0, str(folder))
    spec.loader.exec_module(m)
    return m


def p1_console(folder: Path) -> list[dict]:
    p = folder / "out" / "result.json"
    if not p.is_file():
        return [line(False, "", "Нет файла out/result.json. Запустите программу: она должна скачать результат в папку out.")]
    r = json.loads(p.read_text(encoding="utf-8"))
    seg = r["level"]["best_segment"]
    return [line(r["id"] == "Из консоли", "Результат относится к вашему срезу.", "Срез должен называться «Из консоли»."),
            line((folder / "out" / "contours.geojson").is_file(), "Контуры скачаны.", "Нет файла out/contours.geojson: скачайте весь результат."),
            line(seg in ("L3", "L4", "L5"), f"Уровень определён: {seg}, верный ответ L4.", f"Уровень {seg} далеко от верного L4: тот ли снимок загружен?")]


def density_truth(truth: dict) -> dict[str, float]:
    from shapely.geometry import shape
    area: dict[str, float] = {}
    for f in truth["regions"]["features"]:
        n = f["properties"]["name"]
        area[n] = area.get(n, 0) + shape(f["geometry"]).area * (truth["um_per_px"] / 1000) ** 2
    return {n: sum(q["region"] == n for q in truth["neurons"]) / a for n, a in area.items()}


def write_density_data(folder: Path, position: str, seed: int, um_per_px: float) -> dict:
    """Файлы того же вида, что отдаёт система: таблица нейронов и области."""
    _, truth = synthetic.section(position, "neun", seed, um_per_px)
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "neurons.csv").write_text("id,x_px,y_px,side,region\n" + "".join(f"{i + 1},{q['x']},{q['y']},{q['side']},{q['region']}\n" for i, q in enumerate(truth["neurons"])), encoding="utf-8-sig")
    (folder / "regions.geojson").write_text(json.dumps(truth["regions"], ensure_ascii=False), encoding="utf-8")
    return truth


def p2_python(folder: Path) -> list[dict]:
    f = load(folder, "main").density
    out = []
    with tempfile.TemporaryDirectory() as t:
        for position, seed, um in (("L5_M", 21, 4.0), ("T8_R", 5, 2.5)):
            truth = write_density_data(Path(t) / position, position, seed, um)
            want = density_truth(truth)
            got = f(Path(t) / position / "neurons.csv", Path(t) / position / "regions.geojson", um)
            missing = sorted(set(want) - set(got))
            wrong = [n for n in want if n in got and not math.isclose(got[n], want[n], rel_tol=0.01, abs_tol=0.05)]
            where = f"{position.replace('_', ' ')}, {um:g} мкм/пиксель"
            out.append(line(not missing, f"{where}: есть все области.", f"{where}: нет областей {', '.join(missing)}. Область без нейронов тоже должна быть в ответе, с нулём."))
            hint = f"например, {wrong[0]}: получено {got[wrong[0]]:.1f}, верно {want[wrong[0]]:.1f}" if wrong else ""
            out.append(line(not wrong, f"{where}: плотности верны.", f"{where}: неверная плотность, {hint}. Проверьте перевод пикселей в мм² и сложение обеих сторон."))
    return out


def asymmetry(img: np.ndarray) -> float:
    s = segment.myelin(img)
    x = int(round(s["canal"][0]))
    a, b = float(s["gm"][:, :x].sum()), float(s["gm"][:, x + 1:].sum())
    return abs(a - b) / (a + b)


def p3_task(folder: Path) -> list[dict]:
    from pydantic import ValidationError

    from ..tasks import Context, Task
    task = getattr(load(folder, "my_task"), "TASK", None)
    if not isinstance(task, Task):
        return [line(False, "", "В my_task.py должна быть переменная TASK типа spinalatlas.tasks.Task.")]
    out = [line(task.name.startswith("my."), f"Тип задачи: {task.name}.", "Имя типа должно начинаться с «my.», чтобы не совпасть со встроенными.")]
    try:
        task.params.model_validate({"image": "images/a.png", "лишнее": 1})
        strict = False
    except ValidationError:
        strict = True
    out.append(line(strict, "Неизвестные параметры отклоняются.", "Опечатка в имени параметра останется незамеченной: запретите лишние поля (extra=\"forbid\")."))
    with tempfile.TemporaryDirectory() as t:
        ws = init_workspace(t)
        even = synthetic.section("L4_M", "myelin", 8)[0]
        odd = even.copy()
        h, w = odd.shape[:2]
        odd[int(h * 0.3):int(h * 0.62), int(w * 0.62):int(w * 0.8)] = odd[int(h * 0.75), int(w * 0.75)]  # часть правой половины закрашена белым веществом
        with use_workspace(ws):
            for n, (name, img) in enumerate((("ровный срез", even), ("срез с повреждённой правой половиной", odd))):
                io.imwrite(ws / "images" / f"{n}.png", img)
                p = task.params.model_validate({"image": f"images/{n}.png"})
                out.append(line(task.inputs(p, ws) == [f"images/{n}.png"], f"{name}: файлы задачи объявлены.", f"{name}: inputs должна вернуть путь к снимку, иначе вычислитель на другой машине его не получит."))
                folder_out = Path(t) / f"out{n}"
                folder_out.mkdir()
                r = task.run(p, Context(ws, folder_out)) or {}
                want, got = asymmetry(img), r.get("asymmetry")
                good = isinstance(got, (int, float)) and abs(got - want) < 0.01
                out.append(line(good, f"{name}: асимметрия {want:.3f}.", f"{name}: асимметрия {got}, а должно быть около {want:.3f}."))
                out.append(line((folder_out / "asymmetry.json").is_file(), f"{name}: файл результата записан.", f"{name}: запишите результат в asymmetry.json в папке ctx.out."))
    return out


def predict(position: str, seed: int, ws: Path) -> dict:
    """Уровень синтетического среза: тот же расчёт, что делает система. Если расчёт не удался, ответа нет, но срез из серии не пропадает."""
    with use_workspace(ws):
        io.imwrite("images/s.png", synthetic.section(position, "myelin", seed)[0])
        try:
            r = _run(position, seed, ws)
        except ValueError as e:
            return {"best_segment": None, "refused": True, "error": str(e)}
    return r["result"]["level"]


def _run(position: str, seed: int, ws: Path) -> dict:
    return pipeline.run_config({"id": position, "image": "images/s.png", "stain": "myelin", "um_per_px": 4.0, "level": LEVEL, "candidates": 1, "min_agreement": 0.7},
                               ws / "runs" / f"{position}-{seed}")


def p4_project(folder: Path) -> list[dict]:
    p = folder / "report.json"
    if not p.is_file():
        return [line(False, "", "Нет файла report.json. Запустите программу.")]
    d = json.loads(p.read_text(encoding="utf-8"))
    rows = d.get("sections", [])
    order = atlas.SEGMENTS
    try:
        near = [r["predicted"] is not None and abs(order.index(r["position"].split("_")[0]) - order.index(r["predicted"])) <= 1 for r in rows]
    except (KeyError, ValueError):
        return [line(False, "", "У каждой записи sections должны быть position, seed, predicted и refused.")]
    share = sum(near) / len(near) if near else 0
    out = [line(len(rows) >= 8, f"Срезов в серии: {len(rows)}.", f"Нужно не меньше 8 срезов, сейчас {len(rows)}."),
           line(len({r["position"].split("_")[0] for r in rows}) >= 4, "В серии не меньше четырёх сегментов.", "Возьмите срезы хотя бы из четырёх разных сегментов."),
           line(isinstance(d.get("accuracy_within_1"), (int, float)) and abs(d["accuracy_within_1"] - share) < 1e-6, f"Точность в пределах сегмента {share:.2f} посчитана верно.",
                f"accuracy_within_1 должно быть {share:.4f}: доля срезов, где ответ отличается не больше чем на сегмент."),
           line(d.get("refused") == sum(bool(r.get("refused")) for r in rows), "Число отказов верно.", "Число отказов refused не совпадает со строками sections."),
           line(len(str(d.get("conclusion", "")).strip()) >= 120, "Вывод написан.", "Напишите вывод (conclusion) хотя бы в 120 знаков: что получилось, где метод ошибся и почему эти числа нельзя переносить на настоящие срезы.")]
    if rows:
        with tempfile.TemporaryDirectory() as t:
            ws = init_workspace(t)
            again = [r for r in (rows[0], rows[-1]) if predict(r["position"], int(r["seed"]), ws)["best_segment"] != r["predicted"]]
        out.append(line(not again, "Повторный расчёт двух срезов дал те же ответы.", "Повторный расчёт дал другой уровень: записывайте то, что выдала программа, и seed каждого среза."))
    return out


JUDGES = {"p1_console": p1_console, "p2_python": p2_python, "p3_task": p3_task, "p4_project": p4_project}


def main() -> None:
    io.utf8_console()
    out = sys.stdout
    sys.stdout = sys.stderr  # вывод программы ученика не должен попасть в ответ
    try:
        r = JUDGES[sys.argv[1]](Path(sys.argv[2]).resolve())
    except Exception as e:
        tail = traceback.format_exc().strip().splitlines()[-3:]
        r = [{"ok": False, "text": f"Программа остановилась с ошибкой: {type(e).__name__}: {e}", "detail": "\n".join(tail)}]
    print(json.dumps(r, ensure_ascii=False), file=out)


if __name__ == "__main__":
    main()
