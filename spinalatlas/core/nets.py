"""Поиск нейронов готовыми сетями: Cellpose-SAM, дополненный StarDist. Нужна установка spinalatlas[worker]."""
from __future__ import annotations

from importlib.util import find_spec


def missing() -> list[str]:
    """Чего не хватает для работы сетей."""
    return [n for n in ("torch", "cellpose", "onnxruntime") if find_spec(n) is None]


def segment_file(image, out, params: dict, say) -> dict:
    raise NotImplementedError("сети подключаются на следующем этапе")
