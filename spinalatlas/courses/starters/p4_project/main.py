"""Проверка определения уровня на рисованных срезах."""
import json
import tempfile
from pathlib import Path

from spinalatlas.core import atlas
from spinalatlas.core.paths import init_workspace
from spinalatlas.learn.judge import predict

# Серия: позиция атласа и seed. Составьте её до запуска: не меньше 8 срезов из 4 и более сегментов
SERIES = [("L4_M", 1), ("L6_M", 2)]

CONCLUSION = """
Напишите вывод: что получилось, где программа ошиблась, почему это нельзя переносить на настоящие срезы.
"""

rows = []
with tempfile.TemporaryDirectory() as folder:
    workspace = init_workspace(folder)
    for position, seed in SERIES:
        level = predict(position, seed, workspace)  # если расчёт не удался, best_segment равен None: это тоже результат
        rows.append({"position": position, "seed": seed, "predicted": level["best_segment"], "refused": level["refused"]})
        print(f"{position}: ответ {level['best_segment']}{', отказ' if level['refused'] else ''}", flush=True)

order = atlas.SEGMENTS  # все сегменты по порядку, от C1 до Co2
# Посчитайте долю строк, где predicted отличается от верного сегмента не больше чем на один, и число отказов
accuracy = None
refused = None

Path("report.json").write_text(json.dumps({"sections": rows, "accuracy_within_1": accuracy, "refused": refused, "conclusion": CONCLUSION.strip()},
                                          ensure_ascii=False, indent=1), encoding="utf-8")
print("записан report.json; сегментов в списке:", len(order))
