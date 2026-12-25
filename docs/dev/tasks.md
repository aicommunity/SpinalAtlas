# Как добавить тип задания

Тип задания — это описание параметров и функция. Очередь, форма в интерфейсе, журнал, отмена и вычислители на других машинах достаются ему бесплатно. Тот же материал с проверяемым упражнением есть в курсе: урок «Свой тип задания».

## Пример

```python
# my_lab/tasks.py
import json

from pydantic import BaseModel, ConfigDict, Field

from spinalatlas.core import io, segment
from spinalatlas.tasks import Context, Task


class Params(BaseModel):
    model_config = ConfigDict(extra="forbid")
    image: str = Field(..., title="Снимок", json_schema_extra={"format": "workspace-path"})
    width: int = Field(1047, ge=200, le=4000, title="Ширина для расчёта, пиксели")


def run(p: Params, ctx: Context) -> dict:
    ctx.say(0.1, "Чтение снимка")
    img = io.imread(ctx.path(p.image))
    ctx.say(0.5, "Контуры")
    s = segment.myelin(img, p.width)
    area = int((s["gm"] > 0).sum())
    (ctx.out / "area.json").write_text(json.dumps({"area_px": area}), encoding="utf-8")
    return {"area_px": area}


TASK = Task(name="my-lab.area", title="Площадь серого вещества", about="Площадь в пикселях уменьшенного снимка",
            params=Params, run=run, inputs=lambda p, workspace: [p.image])
```

```toml
# pyproject.toml вашего пакета
[project.entry-points."spinalatlas.tasks"]
my-lab = "my_lab.tasks:TASK"
```

Установите пакет на сервере **и на вычислителях**, перезапустите систему. Тип появится в `spinalatlas job types`.

## Поля Task

| Поле | Значение |
|---|---|
| `name` | уникальное имя с приставкой |
| `params` | модель pydantic; по ней строится форма |
| `run(p, ctx)` | расчёт; возвращает словарь, который можно записать в JSON |
| `inputs(p, workspace)` | файлы рабочего пространства, которые нужны расчёту |
| `needs` | возможности вычислителя, например `("nets",)` |
| `remote` | `False`, если нужно всё рабочее пространство |
| `timeout_s`, `max_attempts` | предел времени и число попыток |

## Правила

1. Файлы пишите только в `ctx.out`, читайте только через `ctx.path`.
2. Всё, что читаете, перечислите в `inputs`. По этому списку сервер копирует входы к расчёту, чтобы его можно было точно повторить. На одной машине забытый файл найдётся и так, а на другой — нет.
3. Предсказуемую ошибку выбрасывайте как `ValueError` с понятным текстом: его увидит пользователь. Повторять такое задание система не станет.
4. Тяжёлые модули импортируйте внутри `run`: описание типа загружается при каждом запуске консоли.
5. Если в папке есть `report.html`, верните `{"report": "report.html"}`, и он откроется на странице расчёта. Скрипты в отчёте не исполняются.
6. Случайность задавайте параметром `seed`.

## Проверка

```python
from spinalatlas.core.paths import init_workspace
from spinalatlas.tasks import Context

def test_area(tmp_path):
    ws = init_workspace(tmp_path / "ws")
    ...
    assert TASK.run(TASK.params(image="images/a.png"), Context(ws, tmp_path))["area_px"] > 0
```

> Чужой пакет с типом задания — обычная программа с правами сервера. Ставьте только те, которым доверяете.
