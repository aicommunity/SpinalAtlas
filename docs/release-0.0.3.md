# Изменения в версии 0.0.3

## Главное

Версия `0.0.3` обновляет алгоритмическое ядро (`map_version = 2`, `research_version = 4`, единая байесовская модель серий `sequence.py`), устраняет критические узкие места производительности сервера и веб-редакторов, добавляет пирамидальный тайловый просмотр крупных панорам (WSI > 4096 px) и режим быстрого экспертного ревью для гистолога — при **полной обратной совместимости** точного повтора (`repeat`) расчётов `0.0.1` и `0.0.2`.

## Безопасность, целостность данных и надёжность (Этап 0)

- Защищено скачивание результатов (`/jobs/{id}/files/...` проверяет `is_relative_to`), запрещён перезапуск/подмена входов чужих срезов, ограничено число неудачных попыток входа с одного IP, исключён `sessionStorage`-переход прав.
- Устранены гонки при записи заключений (`conclusion_lock`), падения при перестройке атласа без `atlas.json`, числовые граничные дефекты в `level.py`, `register.py` и `series.py`, синхронизированы справка и документация.

## Алгоритмическое ядро `map_version = 2` (Этап 1A)

- **Равные априорные вероятности сегментов и лог-слияние половин:** устранено смещение в сторону сегментов с тремя позициями, добавлена метрика согласия левой и правой половины `bilateral_agreement`.
- **Единый модуль выравнивания `core/align.py`:** расширенный диапазон наклона `±35°` и защита от выпуклых овалов (`outline.SOLIDITY = 0.94`).
- **Регистрация TPS v2 (`core/register.py`):** якорь центрального канала и точная сериализация преобразований (`Transform`/`Frame`). Официальный бенчмарк `assign`: **A1 вырос с 89,93 % до 90,78 % (порог 90 % выполнен)**, A2–A3 — с 80,60 % до 81,71 %; бенчмарк `register`: улучшены все 6 метрик, 0/166 инверсий.
- **Сегментация NeuN и клетки:** масштабно-адаптивные `CellParams`, нормированная локальная коррекция освещённости (без краевого ореола склейки), тайловый Cellpose для панорам, CUDA-провайдер ONNX для StarDist, перевод `outline_net.py` на ONNX Runtime, облачный `segment.neun` с `cKDTree` и единый стиль отчётов NeuN.

## Производительность сервера и редакторов (Этап 1B)

- Серверный mtime/size-кэш метаданных и проектная выборка `by_project()` (`GET /projects/{pid}` для 200 срезов < 50 мс), SQLite-индексы очереди, неблокирующая очистка в `finish()`, single-flight и LRU-кэш `state/thumbs/` (до 1 ГБ).
- Однократная загрузка ZIP-архива при импорте (`staging_id` в `state/staged/`), эндпоинты отката ручной разметки `DELETE /api/v1/sections/{sid}/{gray|points|control|borders}` с сохранением истории.
- Гибридный `<canvas>` + `SpatialGrid` в `Points.tsx` и `Result.tsx` (60 FPS и мгновенный клик на >20 000 нейронов), учёт `quarter_turns` в `Points.tsx` и `Scale.tsx`, горячие клавиши и `onCancel`, отложенная проверка `selfCrossing()` при перетаскивании в `Gray.tsx`, пакетное сохранение порядка в `Series.tsx` и debounce в `Figure.tsx`.

## Вероятностная оценка `v4` и единая модель серий (Этап 2A)

- Единый модуль морфологии `core/morphology.py` (16 активных признаков рогов, исключены 19 нулевых колонок) и детерминированные генераторы ресурсов `build/{section_v4,evidence_bank,series_reference}.py`.
- **Регуляризованная вероятностная модель `research_version = 4`** (`resources/section/v4.json`, 11 глобальных скалярных параметров, без каскада ~60 правил) показывает сегмент, **90 % доверительный интервал** и вероятности отделов даже при отказе основного метода:
  - Строгий LOAO (`N = 267`, 3 открытые кошки): `±1 = 85,0 %`, `±2 = 97,4 %`, `MAE = 0,79`, отдел `94,4 %`, `NLL = 1,46`, `CI90 = 97,0 %`.
  - Стресс-тест (`+20 %` растяжение + `15 %` асимметрия + `±10°` наклон): `±1 = 80,5 %`, `MAE = 1,06`, отдел `95,1 %`, `CI90 = 94,8 %`.
  - Невиденные синтетические животные (`N = 166`): превосходит `v3` по точности отдела (`78,9 %` против `72,9 %`) и `MAE` (`2,98` против `3,72`).
- **Единый байесовский декодер серий `core/sequence.py`** (`resources/sequence/model_v2.json`): поддерживает режим порядка и физические координаты `distance_mm` с региональной усадкой, 90 % интервалами, флагами разрыва `> 8 мм`, NeuN и котятами.
- **Приёмка разметки гистолога:** добавлен сравнительный скрипт `tools/eval_histologist.py` (`0.0.2` vs `0.0.3`, директория, ZIP и `--synthetic`). Независимая валидация на разметке гистолога запланирована после поступления экспертных данных (цикл `0.1.0`).

## Тайловый WSI-просмотр, UX, быстрое ревью и CLI (Этап 2B)

- **Пирамидальные тайлы WSI (`> 4096 px`):** `server/tiles.py` (`GET /sections/{id}/tiles/info` и `/tiles/{z}/{x}/{y}.jpg`, 512×512, `tifffile` для пирамидальных TIFF, кэш + single-flight) и прогрессивный `Canvas.tsx` во всех редакторах.
- **Модульный `Result`, `v4` и шкала `мм`:** разбиение `Result.tsx` на модули, таблица `v4`, переключение оси графика серии «По номеру / По расстоянию, мм» с 90 % интервалами и разрывами `> 8 мм`, упрощённое заключение с прямой кнопкой «Пересчитать для …», клавиатурный зум/пан, ARIA-вкладки, баннер потери связи, доступный `<ConfirmDialog>`, отказ от сырых `fetch()` и жёстких размеров `1494×1931`.
- **Вопросы к эксперту и быстрое ревью (`/projects/{pid}/review`):** встроенный опросник (`projects/{pid}/questions.json`), который переносится и объединяется внутри ZIP-архива проекта вместе с контурами; заметные баннеры прогресса на списке проектов, странице проекта, среза и карты; пошаговый ввод типизированных ответов (`segment` с уверенностью, `age`, `choice`, `text`), прямой переход к правке контура и возврат обратно, конструктор вопросов в интерфейсе, команды CLI `project questions init/show/set/export` и прямое чтение экспертных ответов из ZIP в `tools/eval_histologist.py`.
- **Импорт архивов, удаление проектов и очистка корзины:**
  - Чанковая возобновляемая загрузка ZIP (`/api/v1/archive/uploads`, чанки по 8 МБ, авто-повтор и продолжение после обрыва) и фоновые задачи предпросмотра/импорта (`/api/v1/archive/tasks`) с прогресс-баром, фазами и кнопкой «Свернуть в фон» без повторной распаковки архива.
  - Точная диагностика конфликтов HTTP `409` (текст причины от сервера показывается прямо в окне импорта и поверх диалога в Top Layer, включая ссылку в «Корзину» при удалённом дубликате).
  - При импорте существующего проекта предлагается явный выбор: **«Обновить существующий проект»** (`mode="merge"`) или **«Загрузить как новый проект»** (`mode="copy"`, создаёт независимую копию с новыми идентификаторами без конфликтов).
  - Удаление проектов в корзину (`DELETE /api/v1/projects/{pid}?cascade=true`, переносит проект, все его срезы и их расчёты одним действием, с восстановлением из корзины), удаление отдельных записей и полная очистка корзины (`DELETE /api/v1/trash`, `DELETE /api/v1/trash/{item}`), а также CLI-команды `project delete --cascade`, `project import --as-new`, `trash purge`.
- **Единый инкрементальный установщик Windows и подготовка дельта-обновлений (`update-cpu` / `update-cuda`):**
  - Все установщики (`lite`, `client`, `full`, `full-cpu`, а также новые автономные `update-cpu` и `update-cuda`) при обновлении поверх совместимой установки автоматически переиспользуют Python, неизменные пакеты (через NTFS hardlink в новый каталог `r/<new>` с копированием изменяемых файлов и релокацией `Scripts/*.exe` через `relocate_runtime.py`) и веса `cpsam_v2` (с проверкой SHA-256) для обоих уровней: `AppOnly` (тот же lock) и `LockDelta` (частичное изменение колёс).
  - Сохранены атомарное переключение `InstallSwitch` с полным откатом, принудительная полная установка в режиме `repair`, автоматический откат на чистую установку в `lite`/`full`/`full-cpu` при сбое быстрого пути и **всегда полный инференс нейросетей** (StarDist + Cellpose) плюс проверка `Scripts\spinalatlas.exe` в `runtime_validation.py`.
  - В `installer/build/` добавлена сборка автономных дельта-обновлений `update-cpu` и `update-cuda` (`--from <git-ref|build-report.json>`) и переносимых ZIP-архивов (`--zip`); публикация отдельных файлов `SpinalAtlasUpdate-*` начнётся с релиза `0.0.4` (обновление с `0.0.3`).
- **Точечные исправления ядра `map_version = 2`:** автоматическое восстановление микро-самопересечений от округления `float64` после аффинного переноса валидных полигонов (`pipeline.py`, `pipeline_neun.py`) и отсечение узкого вентрального язычка нейросетевого контура (`segment.py`).
- **Пакетные операции и CLI-паритет:** массовое изменение окраски/масштаба/поворота и запуск расчётов в проекте; новые команды CLI `section process` (полные параметры), `section conclusion`, `section revert`, `series show/set`, `project summary`, `animals`, `sources list`, `trash list/restore`, `worker-token list/add/revoke`.

---

## English Summary (0.0.3)

SpinalAtlas `0.0.3` introduces core pipeline `map_version = 2` (equal segment priors, log-space bilateral fusion, ±35° alignment, canal-anchored TPS v2 lifting official NeuN `assign` A1 to **90.78%**, scale-aware tiled Cellpose + CUDA ONNX StarDist), replaces the ad-hoc `v1–v3` rule cascade with regularized probabilistic **`research_version = 4`** (LOAO ±1 = 85.0%, region = 94.4%, CI90 = 97.0%, decoupled from primary refusal) and unified Bayesian **`core/sequence.py`** (order + `distance_mm` with 90% CI, NeuN, and kittens), adds pyramidal **WSI tile streaming (`> 4096 px`)**, `<canvas>` + `SpatialGrid` 60 FPS neuron rendering, a dedicated **histologist quick-review mode** with JSON/CSV export, chunked resumable background ZIP import with merge-or-copy choice, cascade project deletion and Trash purge, unified incremental Windows installer upgrades (`AppOnly` and `LockDelta` via NTFS hardlinks + `relocate_runtime.py` with full neural-network validation and `update-cpu`/`update-cuda` builders ready for `0.0.4`), batch project operations, and full CLI parity—while preserving bit-exact `repeat` replay for `0.0.1` and `0.0.2` runs. Independent expert histologist benchmark validation is scheduled for the `0.1.0` cycle using `tools/eval_histologist.py`.
