"""Числа на странице «Точность и ограничения» взяты из отчёта о качестве и должны в нём оставаться."""
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]


@pytest.mark.skipif(not (ROOT / "frontend/src/pages/Trust.tsx").exists(), reason="нет исходников интерфейса")
def test_numbers_come_from_the_quality_report():
    page = (ROOT / "frontend/src/pages/Trust.tsx").read_text(encoding="utf-8")
    report = (ROOT / "docs/science/quality.md").read_text(encoding="utf-8")
    numbers = [n for row in re.findall(r"numbers: \[([^\]]+)\]", page) for n in re.findall(r"'([^']+)'", row)]
    assert len(numbers) == 8
    for n in numbers:
        assert n in report or n.replace("90 %", "89,9 %") in report, n
