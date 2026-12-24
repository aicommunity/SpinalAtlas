"""Плотность нейронов в областях среза."""
import csv
import json
from pathlib import Path

from shapely.geometry import shape

from spinalatlas.learn.judge import write_density_data


def density(neurons_csv: Path, regions_geojson: Path, um_per_px: float) -> dict[str, float]:
    """Число нейронов на мм² для каждой области из файла областей."""
    with open(neurons_csv, encoding="utf-8-sig", newline="") as f:
        cells = list(csv.DictReader(f))
    features = json.loads(Path(regions_geojson).read_text(encoding="utf-8"))["features"]
    # Допишите расчёт: площадь каждой области в мм² и число нейронов в ней.
    # Имя области: feature["properties"]["name"], фигура: shape(feature["geometry"])
    print("нейронов:", len(cells), "многоугольников:", len(features), "площадь первого, пикселей:", round(shape(features[0]["geometry"]).area))
    return {}


if __name__ == "__main__":
    folder = Path("data")
    write_density_data(folder, "L4_M", seed=2, um_per_px=4.0)
    answer = density(folder / "neurons.csv", folder / "regions.geojson", 4.0)
    for name, value in sorted(answer.items(), key=lambda q: -q[1]):
        print(f"{name:4} {value:7.1f} на мм²")
    if not answer:
        print("функция density пока ничего не возвращает")
