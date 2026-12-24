"""Свой тип задания: асимметрия серого вещества."""
import json

from pydantic import BaseModel, Field

from spinalatlas.core import io, segment
from spinalatlas.tasks import Context, Task


class Params(BaseModel):
    # Запретите неизвестные параметры
    image: str = Field(..., title="Снимок", json_schema_extra={"format": "workspace-path"})


def run(p: Params, ctx: Context) -> dict:
    ctx.say(0.1, "Чтение снимка")
    img = io.imread(ctx.path(p.image))
    ctx.say(0.4, "Контуры")
    s = segment.myelin(img)
    if s["canal"] is None:
        raise ValueError("канал не найден")
    x = round(s["canal"][0])  # столбец канала на уменьшенном снимке
    print("ширина маски:", s["gm"].shape[1], "столбец канала:", x)
    # Посчитайте площади слева и справа от столбца x и асимметрию |Л - П| / (Л + П)
    asymmetry = None
    (ctx.out / "asymmetry.json").write_text(json.dumps({"asymmetry": asymmetry}), encoding="utf-8")
    return {"asymmetry": asymmetry}


TASK = Task(name="my.asymmetry", title="Асимметрия серого вещества", about="Насколько различаются площади левой и правой половины",
            params=Params, run=run, inputs=lambda p, workspace: [])  # Перечислите нужные файлы
