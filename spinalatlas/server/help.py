"""Справка внутри программы: короткие статьи из spinalatlas/help. Одинакова у сервера и клиента."""
from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from fastapi import APIRouter

HELP = Path(__file__).resolve().parents[1] / "help"
router = APIRouter()


@lru_cache(1)
def articles() -> list[dict]:
    out = []
    for p in sorted(HELP.glob("*.md")):
        title, _, text = p.read_text(encoding="utf-8").partition("\n")
        out.append({"id": p.stem.split("-", 1)[1], "title": title.removeprefix("# ").strip(), "text": text.strip()})
    return out


@router.get("/help")
def all_articles():
    """Не секретна и не зависит от данных, поэтому входа не требует."""
    return articles()
