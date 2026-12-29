# SpinalAtlas 0.0.2 · Alpha

[English](#english) · [Установка](docs/user/install.md) · [Как проверить оценку](docs/science/quality.md)

Исследовательская альфа для картирования поперечных срезов спинного мозга кошки. Перед обновлением сохраните копию рабочей папки с проектами, исходными снимками и разметкой.

## Изменения

- На миелиновом срезе взрослой кошки доступна дополнительная оценка сегмента. Разверните её на странице результата. При пересмотре профиля сравните исходный пик, свидетельство формы и пересчитанный пик. При сужении или расширении вентральных рогов оценка может измениться. Обе пробы видны в карточке и отчёте.
- Сравнение формы после компенсации растяжения помогает проверять смешение верхнегрудных и поясничных срезов. Для неполных серий одного животного можно сопоставить гипотезы с учётом измеренных расстояний, включая пропуски.
- Рабочая карта, ручная позиция, принятые решения и ограничения диапазона сохраняют приоритет. Точное повторение использует сохранённую версию метода. Для применения текущей версии выберите новый расчёт.
- Усилены проверки переноса проектов, возраста животного, входных данных и геометрии карты. Улучшены отмена и восстановление установки Windows, поддержка путей и ярлыков с кириллицей. Добавлен автономный вариант Full CPU.

## Как установить

| Для Windows x64 | Что подготовить |
|---|---|
| Full CPU без сети | `SpinalAtlasSetup-0.0.2-x64-full-cpu.exe` и соответствующие части модели CPSAM |
| Full c поддержкой CUDA без сети | `SpinalAtlasSetup-0.0.2-x64-full.exe`, части CPSAM и CUDA-пакета PyTorch |
| Lite с загрузкой компонентов | `SpinalAtlasSetup-0.0.2-x64-lite.exe` и доступ в интернет |
| Клиент отдельного сервера | `SpinalAtlasSetup-0.0.2-x64-client.exe` |

Для автономной установки скопируйте EXE и все его BIN в одну папку. Точный список для каждого варианта указан в `offline_files` файла `build-report.json`. Проверьте файлы по `SHA256SUMS.txt`. Запускайте только EXE. Установщики не подписаны.

Для установки из Python-пакета создайте чистое окружение CPython 3.10–3.13 и выполните команды ниже. Для автоматической детекции нейронов нужны дополнительные зависимости и веса.

```shell
python -m pip install ./spinalatlas-0.0.2-py3-none-any.whl
python -m pip check
spinalatlas --version
spinalatlas init sample
spinalatlas -w sample up --open
```

**Ограничения.** Профили показывают сходство с образцами. Их веса не дают вероятности правильного ответа. Форма соседних грудных сегментов может быть очень похожей. Устойчивая гипотеза тоже бывает неверной. Повторные искажения известных срезов и снимки, сгенерированные из того же атласа, не подтверждают точность на новом животном. Для научной интерпретации нужна независимая проверка гистологом.

## English

This research alpha maps transverse sections of the feline spinal cord. Back up the project workspace, original images and annotations before upgrading.

- New adult myelin jobs show a second segment estimate. Expand it to inspect profile changes and sensitivity to narrowing and widening the ventral horns. Separately normalized gray and cord shapes help resolve upper thoracic versus lumbar conflicts.
- Partial series from a single animal can be compared using measured distances. The primary map, manual position, accepted decisions and range constraints retain priority. Exact replay preserves the previous method. Start a new calculation to apply the updated method.
- This release adds checks for project transfers, specimen age, inputs and map geometry. Windows setup improves cancellation, recovery and Unicode paths. Full CPU provides a separate offline option.

For Windows x64, choose Lite for online installation, Client for a remote server, Full CPU for offline CPU use, or Full for offline installation with CUDA support. Keep the chosen EXE alongside every BIN listed for that variant under `offline_files` in `build-report.json`. Verify `SHA256SUMS.txt` and run the EXE only. The installers are unsigned. The wheel commands above apply to a clean CPython 3.10–3.13 environment. Automatic neuron detection requires extra dependencies and model weights.

**Limitations.** The weights measure similarity. They do not give calibrated probabilities of correctness. A stable estimate can still be wrong. Repeated deformations and synthetic images derived from the reference atlas cannot establish accuracy on new animals. Independent histological review remains necessary.
