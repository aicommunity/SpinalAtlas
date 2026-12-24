"""Обработка среза командами spinalatlas."""
import re
import subprocess
import sys
from pathlib import Path

from spinalatlas.core import io, synthetic

NAME = "Из консоли"


def run(*words: str, ok: bool = True) -> str:
    """Выполняет команду spinalatlas и возвращает её вывод. При ошибке останавливает программу."""
    print(">", "spinalatlas", *words, flush=True)
    r = subprocess.run([sys.executable, "-m", "spinalatlas", *words], stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    text = r.stdout.decode("utf-8")
    print(text, flush=True)
    if ok and r.returncode != 0:
        sys.exit("команда не удалась, дальше идти нельзя")
    return text


image = Path("section.png").resolve()
io.imwrite(image, synthetic.section("L4_M", "myelin", seed=40)[0])

if NAME not in run("section", "list"):  # при повторном запуске снимок уже загружен
    # ШАГ 1. Загрузите снимок str(image): название NAME, окраска myelin, масштаб 4 мкм на пиксель
    ...

section = re.search(rf"^(\S+)\s+{NAME}", run("section", "list"), re.M)
if not section:
    sys.exit("срез не загружен: допишите шаг 1")

# ШАГ 2. Обработайте срез section[1] конвейером myelin и дождитесь конца
output = ""

job = re.search(r"\((\w{16})\)", output)
if not job:
    sys.exit("задание не выполнено: допишите шаг 2 и сохраните вывод команды в output")

# ШАГ 3. Скачайте результат задания job[1] в папку out
...

print("готово" if Path("out/result.json").exists() else "нет файла out/result.json: допишите шаг 3")
