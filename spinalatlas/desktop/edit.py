"""Обводка пластин в napari. Запуск на рабочем столе: spinalatlas desktop edit L4_M."""
from __future__ import annotations

import numpy as np

from ..core import atlas, lamina

HELP = """1. Слой «линии», Add polylines: точки вдоль пунктира
   через 50-100 px, двойной щелчок завершает линию.
   Замкнутое ядро: последняя точка рядом с первой.
2. «Притянуть»: линии ложатся на пунктир.
3. Выберите имя, слой «подписи», Add points:
   одна точка в каждую область.
   «?» — область в атласе не подписана.
4. Слой «условные»: граница, которой в атласе нет.
   Не притягивается и помечается в результате.
5. «Проверить» и «Сохранить»."""


def setup(viewer, pid: str) -> dict:
    """Слои редактора. Координаты слоёв — пиксели страницы атласа."""
    pos = atlas.load()[pid]
    page, e = lamina.page_image(pos), lamina.load_edit(pid)
    viewer.add_image(page, name="схема", colormap="gray")
    ref = viewer.add_shapes([lamina.to_px(pos["gray_matter"].exterior.coords, pos)], shape_type="path", name="контур",
                            edge_color="lime", edge_width=1, opacity=0.6)
    ref.editable = False
    regs = viewer.add_shapes(None, ndim=2, name="области", opacity=0.35)
    regs.editable = False
    lines = viewer.add_shapes([lamina.to_px(q, pos) for q in e["lines"]] or None, ndim=2, shape_type="path", name="линии",
                              edge_color="red", edge_width=1.5)
    virtual = viewer.add_shapes([lamina.to_px(q, pos) for q in e["virtual"]] or None, ndim=2, shape_type="path", name="условные",
                                edge_color="magenta", edge_width=1.5)
    pts = lamina.to_px([xy for _, xy in e["labels"]], pos) if e["labels"] else np.empty((0, 2))
    labels = viewer.add_points(pts, name="подписи", size=8, face_color="yellow",
                               features={"name": np.array([n for n, _ in e["labels"]], dtype=object)},
                               text={"string": "{name}", "color": "blue", "size": 10, "translation": np.array([-9, 0])})
    return {"id": pid, "pos": pos, "cost": lamina.cost_map(page), "status": e["status"], "lines": lines, "virtual": virtual, "labels": labels, "regions": regs}


def read(s: dict) -> tuple[list, list, list]:
    lines, virtual = ([lamina.to_mm(q, s["pos"]) for q in s[k].data] for k in ("lines", "virtual"))
    xy = lamina.to_mm(s["labels"].data, s["pos"]) if len(s["labels"].data) else []
    return lines, virtual, [(str(n), tuple(p)) for n, p in zip(s["labels"].features["name"], xy)]


def snap_all(s: dict) -> None:
    out = []
    for q in s["lines"].data:
        closed = len(q) > 3 and np.linalg.norm(q[0] - q[-1]) < 15
        out.append(lamina.snap(q[:-1] if closed else q, s["cost"], closed))
    if out:
        s["lines"].data = [(q, "path") for q in out]


def check(s: dict) -> list[str]:
    lines, virtual, labels = read(s)
    regs, problems = lamina.regions(s["pos"]["gray_matter"], lines + virtual, labels)
    s["regions"].data = []
    if regs:
        rng = np.random.default_rng(3)
        s["regions"].add_polygons([lamina.to_px(r["polygon"].exterior.coords, s["pos"]) for r in regs],
                                  face_color=np.c_[rng.uniform(0.2, 1, (len(regs), 3)), np.ones(len(regs))], edge_width=0)
    return problems


def save(s: dict) -> list[str]:
    check(s)
    lines, virtual, labels = read(s)
    return lamina.save(s["id"], s["pos"], lines, labels, "обведено человеком", virtual)


def build_window(pid: str, show: bool = True):
    """Окно редактора со всеми кнопками. Возвращает окно, состояние и кнопки."""
    import napari
    from magicgui.widgets import ComboBox, Container, Label, PushButton

    viewer = napari.Viewer(title=f"SpinalAtlas: {pid}", show=show)
    s = setup(viewer, pid)
    name = ComboBox(label="имя", choices=[*lamina.LAMINAE, *lamina.NUCLEI, lamina.UNNAMED])
    msg = Label(value=HELP)

    def set_name(v):
        s["labels"].feature_defaults = {"name": v}

    def report(problems, ok):
        msg.value = "\n".join(problems) or ok

    name.changed.connect(set_name)
    set_name(name.value)
    b = [PushButton(text=t) for t in ("Притянуть", "Проверить", "Сохранить")]
    b[0].changed.connect(lambda *_: snap_all(s))
    b[1].changed.connect(lambda *_: report(check(s), "Проблем нет"))
    b[2].changed.connect(lambda *_: report(["Сохранено, но есть замечания:", *p] if (p := save(s)) else [], "Сохранено, проблем нет"))
    viewer.window.add_dock_widget(Container(widgets=[*b[:1], name, *b[1:], msg]), name="пластины", area="right")
    viewer.layers.selection.active = s["lines"]
    return viewer, s, {"snap": b[0], "check": b[1], "save": b[2], "name": name}


def open_window(pid: str) -> None:
    import napari
    keep = build_window(pid)  # ссылка нужна, пока окно открыто
    napari.run()
    del keep
