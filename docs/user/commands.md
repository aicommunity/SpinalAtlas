# Команды

Всё, что есть в интерфейсе, доступно из консоли. В Windows откройте ярлык **SpinalAtlas — Консоль**. Справку по любой команде даёт `--help`.

## Запуск

| Команда | Что делает |
|---|---|
| `spinalatlas up` | запустить систему; `--open` откроет браузер |
| `spinalatlas down` | остановить её |
| `spinalatlas client` | только интерфейс и курс |
| `spinalatlas worker` | считать для другого сервера |
| `spinalatlas service install` | запускать автоматически |
| `spinalatlas doctor` | проверить установку |

## Работа

```bash
spinalatlas project add "Кошка 12" --animal 12 --species кошка --age adult --group контроль
spinalatlas section add срез.png --name "Опыт 12" --project koshka-12 --stain myelin --um-per-px 0.65
spinalatlas section list --project koshka-12
spinalatlas project export koshka-12 --out koshka.zip   # для другой установки
spinalatlas project import koshka.zip --preview
spinalatlas project import koshka.zip
spinalatlas section process opyt-12 --pipeline myelin --wait
spinalatlas job list
spinalatlas job logs НОМЕР --follow
spinalatlas job download НОМЕР папка
spinalatlas job repeat НОМЕР --wait
```

`job repeat` считает ещё раз с входами, какими они были тогда, и сравнивает результат. Код возврата ненулевой, если числа не совпали.

`--pipeline` принимает `myelin` (карта пластин) и `neurons` (поиск нейронов и карта). С ключом `--wait` команда ждёт конца расчёта. Если он не удался, код возврата будет ненулевым: это удобно в скриптах.

Любой тип расчёта можно поставить напрямую:

```bash
spinalatlas job types
spinalatlas job submit cells.segment -P image=images/opyt-12/image.png -P cellpose_size=60
```

## Другой сервер

```bash
spinalatlas connection find                             # серверы в этой сети
spinalatlas connection add http://сервер:8420 --name лаборатория --user анна
spinalatlas section list --server лаборатория
```

## Из Python

```python
from spinalatlas.client import api

with api.connect() as s:          # или connect("лаборатория")
    for section in s.get("/sections"):
        print(section["id"], section["name"])
    job = s.process("opyt-12", "myelin")[0]
    print(s.wait(job["id"])["state"])
```

## Без системы

Две команды считают сразу, без очереди. Они нужны для проверок и отладки:

```bash
spinalatlas run настройка.yaml    # обработать срез по файлу настройки
spinalatlas eval register         # запустить проверку качества
```
