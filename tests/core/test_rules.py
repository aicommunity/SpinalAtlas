"""Правила кода, нарушение которых трудно заметить глазами."""
import ast
from pathlib import Path

import spinalatlas

ROOT = Path(spinalatlas.__file__).parent
CALLS = {"run", "Popen", "check_output", "check_call", "call"}


def test_every_child_process_has_its_own_input():
    """Вход частей системы читает отдельный поток; программа, унаследовавшая такой вход, на Windows зависает."""
    bad = []
    for p in ROOT.rglob("*.py"):
        if "starters" in p.parts:
            continue
        for n in ast.walk(ast.parse(p.read_text(encoding="utf-8"))):
            if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and isinstance(n.func.value, ast.Name) and n.func.value.id == "subprocess" and n.func.attr in CALLS \
                    and not any(k.arg in ("stdin", None) for k in n.keywords):
                bad.append(f"{p.relative_to(ROOT)}:{n.lineno}")
    assert not bad, bad
