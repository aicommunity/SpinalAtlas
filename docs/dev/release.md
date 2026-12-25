# Выпуск версии

## Перед выпуском

1. Все тесты проходят, проверки качества дают прежние числа или изменение описано.
2. Версия верна в `spinalatlas/__init__.py` и `CITATION.cff`. До первого выпуска в PyPI это 0.0.1; сборки с одним номером различаются датой и коммитом (`spinalatlas --version`).
3. Интерфейс собран: `npx vite build`.
4. Документация собирается: `python docs/build.py папка`. Битая ссылка остановит сборку.

## Пакет pip

```bash
rm -rf build dist
python -m build
python -m twine check dist/*
python -m twine upload dist/*
```

Тест `tests/core/test_package.py` проверяет, что в пакет вошло всё нужное и не попало ничего закрытого.

## Установщики Windows

Собираются на Windows x64 с Python 3.13 и Visual Studio (или Build Tools) с .NET Framework 4.7.2:

```powershell
python -m pip install -r installer\build\requirements.txt
python installer\build\locks.py client --refresh
python installer\build\locks.py cpu --refresh
python installer\build\locks.py cuda --refresh
python installer\build\build.py
```

`--refresh` нужен только при смене версий пакетов: он скачивает около 3 ГБ и переписывает списки с контрольными суммами. Обычная сборка берёт готовое из `installer\.cache`.

Проверка собранного установщика не трогает реестр и меню «Пуск»:

```powershell
powershell -ExecutionPolicy Bypass -File installer\tests\smoke.ps1 -Setup installer\dist\0.0.1\SpinalAtlasSetup-0.0.1-x64-client.exe -Profile client
```

Она ставит программу в отдельную папку, запускает, ставит поверх, удаляет и проверяет, что данные остались.

Обновление поверх прежней сборки проверяется отдельно: срез и результат должны остаться, пересчёт — дать те же числа.

```powershell
powershell -ExecutionPolicy Bypass -File installer\tests\upgrade_smoke.ps1 -Old прежний-full.exe -New installer\dist\0.0.1\SpinalAtlasSetup-0.0.1-x64-full.exe -Profile cpu
```

### Как устроен установщик

- `installer/windows/Setup` — мастер и установка, `Launcher` — значок возле часов и ярлыки. C#, .NET Framework 4.7.2: он уже есть в Windows 10.
- Каждая версия ставится в новую папку `r\<время>`. Установщик проверяет её расчётом и только потом переключает `install.json`. При сбое всё возвращается назад.
- `payload.toml` и `locks/*.lock` закрепляют каждый файл контрольной суммой.

Код перенесён из SmarTrain и VirtualComputer.

## Что нельзя класть в репозиторий

Репозиторий публичный: https://github.com/aicommunity/SpinalAtlas. В нём только открытое — код, документация, атлас (CC BY 4.0) и рисованные срезы. На этом программа и работает, и проверяется. Снимки лаборатории, разметка по ним, внутренние адреса и пути хранятся в отдельном рабочем пространстве вне репозитория:

```bash
spinalatlas -w ПАПКА_ЛАБОРАТОРИИ up
```

Перед отправкой это проверяет `tools/check_open.py`. Включите проверку один раз после клонирования, и `git push` с закрытым остановится сам:

```bash
git config core.hooksPath tools/hooks
git config spinalatlas.lab ПАПКА_ЛАБОРАТОРИИ   # если она есть на этой машине
```
