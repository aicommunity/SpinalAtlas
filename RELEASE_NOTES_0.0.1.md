# SpinalAtlas 0.0.1

[English](#english) · [Проверки](RELEASE_PLAN_0.0.1.ru.md) · [Сборка](docs/dev/release.md)

## Русский

**Первая исследовательская альфа-версия.** Номер один у всех пробных сборок. Сверяйте полный коммит и SHA-256 по манифесту комплекта.

Программа переносит карту взрослой кошки от C1 до Co2 на поперечный срез. Начните с проекта одного животного, укажите вид и окраску. Для миелина проверьте контур серого вещества и центральный канал. Для NeuN выберите поиск нейронов или разметку точками. Сопоставьте предложенный сегмент с протоколом. Если нужно изменить его, пересчитайте карту с заданным диапазоном. Примите проверенную карту и скачайте CSV со страницы «Итоги».

- При отказе доступны изображение, причина и исправление. При неизвестном или ином виде переноса кошачьего атласа нет. Возраст для одного расчёта миелина не переносится автоматически на следующий.
- Упорядоченная серия предлагает уровни. При противоречии жёстких ограничений программа сообщает о конфликте. В итогах участвуют только актуальные принятые карты.
- Плотность выражена в профилях на мм². Без масштаба её нет. Нулевое число в измеренной области отличается от отсутствующего измерения. Программа отдельно учитывает назначения, неопределённые профили и профили за пределами контура.
- Входы и архив проекта имеют схему 3. CSV содержит ссылку на расчёт, идентификаторы проекта и среза, отпечатки изображения, атласа и сохранённого наложения. Внешние источники остаются на исходной машине. В импортированном проекте отсутствие сохранённого слоя отмечено явно.
- Чужие правки атласа не меняют встроенную проверку установки. Отдельно оценить свои правки можно командой `spinalatlas eval assign --edited-atlas`.

### Установка и проверка

Работайте с проверенным комплектом из одной сборки. В Windows держите все BIN рядом с автономным EXE. Для установки из wheel выполните команды ниже в новом виртуальном окружении. Для автоматической детекции нужны дополнительные зависимости вычислителя и веса. Базовое окружение поддерживает миелин и ручные точки NeuN.

```shell
python -m pip install ./spinalatlas-0.0.1-py3-none-any.whl
python -m pip check
spinalatlas --version
spinalatlas init sample
spinalatlas -w sample eval atlas
spinalatlas -w sample up --open
```

Начните с уроков 1–3 на учебной копии и проверьте собственный срез. Прежде чем сверять результат с другими установками, сравните данные, версию программы и модель. [Руководство](docs/user/start.md) · [Ограничения и выборки](docs/science/quality.md) · [Уведомления о правах](THIRD_PARTY_NOTICES.md).

На компьютере с Ryzen 7 5800U без CUDA установка Full CPU заняла около 8 минут, Lite CPU с загрузкой — около 16 минут. В это время входит проверка нейросетей. Время анализа панорамы измеряется отдельно.

### Обновление и возврат

Если у расчёта 0.1.0 нет снимка входов или у раннего расчёта 0.0.1 нет идентификатора среза (схема 1), отчёт остаётся в истории. Наложение и обе команды повтора недоступны. [Запустите новый расчёт с исходного среза](docs/user/problems.md), проверьте и примите новую карту перед экспортом. В проверке на одном срезе NeuN новая геометрия сохранила все 1 322 центра, но изменила назначение 160 профилей. Сравнивайте таблицы с учётом версии.

Дождитесь завершения заданий и остановите сервер. Сохраните прежнюю программу и полную закрытую копию рабочего пространства, включая настройки и модели. ZIP проекта не заменяет резервную копию. В каталоге исходников этой сборки можно дополнительно подготовить проверяемую копию исследовательских данных. Пути `snapshot`, `trial` и `back` должны быть новыми. Замените `existing` путём старого пространства.

```shell
python -m tools.workspace_snapshot save existing snapshot
python -m tools.workspace_snapshot verify snapshot
python -m tools.workspace_snapshot restore snapshot trial
python -m tools.workspace_links trial
python -m tools.workspace_links trial --apply
python -m tools.workspace_links trial
```

Сначала прочтите отчёт без записи. Применяйте изменения только к копии. При повторном запуске число изменений должно быть нулевым. Сопоставьте срезы, очередь, правки, заключения и CSV. Старые задания с неподтверждёнными входами доступны для изучения в истории. Для числовой сводки их нужно пересчитать. Для возврата используйте старую программу с нетронутым пространством. Для проверки восстановления в отдельный каталог выполните `python -m tools.workspace_snapshot restore snapshot back`. Этот инструмент не переносит системные настройки, учётные записи, службы и веса моделей.

### Границы применимости

Разметка атласа черновая. В 8 280 назначениях по соседним панелям NeuN L3–L6 согласие для крупных областей составило 89,93 % при пороге 90 %, для пластин и ядер 80,60 % без заданного порога. Уровень в пределах одного сегмента на независимых МР-контурах SPARC с возрастом верен для 66 из 70 сечений утолщений двух кошек. Плотная серия Harnie дала 89,6 % при пороге 90 %. Эти данные использовались для настройки метода. F1 детекции 0,945 измерена на фрагментах одного среза одного животного. Проверяйте новые данные выборочно. Участок ChAT не устанавливает тип отдельной клетки или мышцу.

## English

**First research alpha.** Match the full commit and SHA-256 checksums in the bundle manifest. All trial builds share the same version.

Create one project per animal, specify species and stain, and review the gray matter contour and canal on myelin sections. Use detected cells or manual points on NeuN sections. Compare the estimated level with the protocol, recompute if the level changes, accept the reviewed map and download the summary CSV. A series suggests levels in anatomical order. Incompatible restrictions give a conflict. Refused, outdated and unverified maps are excluded from numeric summaries.

The adult cat atlas spans C1–Co2. Missing or unsupported species prevents projection. An age chosen for one myelin run is not reused automatically. Measurements are two-dimensional profiles per mm². Missing scale means no density. A measured zero is retained. Unassigned and outside profiles are reported separately. Schema 3 records the input conditions and stable identities. The project archive carries a reference to the saved overlay. Locally licensed overlays stay in the original workspace.

**Install** the verified wheel in a fresh virtual environment using the first command block above. Check the version and run the atlas example before opening a project. Automatic detection requires the worker dependencies and model weights. On Windows keep all BIN parts next to the offline installer. See the [installation guide](README.md#install) and [third-party notices](THIRD_PARTY_NOTICES.md).

On a Ryzen 7 5800U without CUDA, Full CPU setup took about 8 minutes and Lite CPU about 16 minutes including downloads. This includes model checks. It does not predict whole-slide processing time.

**Historical maps.** A 0.1.0 job without frozen inputs or an early 0.0.1 job without a stable section ID (schema 1) retains its historical report. Overlay and both rerun actions are blocked. Start a new calculation from the original section, review and accept the map before exporting. On one NeuN section the revised geometry retained all 1,322 centers and changed 160 regional assignments. Record the build when comparing tables.

**Upgrade and rollback.** Finish jobs, stop the server, keep the old application and make a private backup of the entire workspace. The second command block creates a separate research snapshot and trial copy from the matching source checkout. Substitute the original workspace path for `existing`. Inspect the dry run before applying changes to the trial copy. The final scan should report zero changes. Compare images, jobs, edits, conclusions and CSV rows. Recompute any legacy results with incomplete provenance. To roll back, open the untouched workspace with the old application. A separate restore uses `python -m tools.workspace_snapshot restore snapshot back`. This helper does not back up machine settings, accounts, services or model weights.

**Limits.** Borders are provisional. Across 8,280 assignments on adjacent L3–L6 NeuN atlas panels, agreement was 89.93 % for coarse regions (below the 90 % target) and 80.60 % for laminae or nuclei (no preset threshold). On two independent SPARC cats, 66 of 70 sections in the enlargements were within one segment given MRI contours and age. The dense Harnie series reached 89.6 % against a 90 % target on data used for calibration. Detection F1 of 0.945 comes from patches of one section from one animal. Review a sample from each new dataset. A ChAT region cannot establish an individual cell's type or target muscle.
