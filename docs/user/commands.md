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
spinalatlas project import koshka.zip                   # обновить существующий или создать
spinalatlas project import koshka.zip --as-new          # импортировать как отдельный новый проект
spinalatlas project delete koshka-12 --cascade          # перенести проект со срезами и расчётами в корзину
spinalatlas section process opyt-12 --pipeline myelin --level-from L3 --level-to L6 --age adult --contour checked --wait
spinalatlas section conclusion opyt-12 --job НОМЕР --level L4 --note "проверено"
spinalatlas section conclusion opyt-12 --revoke
spinalatlas section revert opyt-12 gray                    # сбросить ручную разметку (сохранив в истории)
spinalatlas series show koshka-12
spinalatlas series set koshka-12 s1 s2 s3 --distance s1=0 --distance s2=2.5 --distance s3=6.0
spinalatlas project summary koshka-12 --csv summary.csv
spinalatlas project questions init koshka-12            # создать опросник для эксперта
spinalatlas project questions show koshka-12            # показать прогресс и ответы
spinalatlas project questions set koshka-12 qs.json     # загрузить свой опросник
spinalatlas project questions export koshka-12 -o out.json
spinalatlas animals --metric density --stain myelin
spinalatlas sources list
spinalatlas trash list
spinalatlas trash restore НОМЕР_В_КОРЗИНЕ
spinalatlas trash purge --yes                           # безвозвратно очистить корзину (или указать НОМЕР_В_КОРЗИНЕ)
spinalatlas worker-token list
spinalatlas worker-token add gpu-lab
spinalatlas worker-token revoke НОМЕР_ТОКЕНА
spinalatlas job list
spinalatlas job logs НОМЕР --follow
spinalatlas job download НОМЕР папка
spinalatlas job repeat НОМЕР --wait
```

`job repeat` считает ещё раз с входами, какими они были тогда, и сравнивает результат. Код возврата ненулевой, если числа не совпали.

`--pipeline` принимает `myelin`, `neurons`, `neurons-from-cells` (с `--cells-job`) и `neurons-from-points`. Доступны параметры `--level-from`, `--level-to`, `--position`, `--age`, `--contour`, `--candidates`, `--min-agreement` и `--priority`. С ключом `--wait` команда ждёт конца расчёта. Если он не удался, код возврата будет ненулевым: это удобно в скриптах.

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
