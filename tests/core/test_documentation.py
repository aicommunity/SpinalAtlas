"""Обе формы справки должны открываться локально — из репозитория и из готовой папки HTML."""
import html
import re
from pathlib import Path

import markdown

from docs import build

ROOT = Path(__file__).resolve().parents[2]


def links(text):
    for raw in re.findall(r'(?:href|src)="([^"]+)"', text):
        target = html.unescape(raw).partition("#")[0]
        if target and ":" not in target:
            yield target


def test_repository_links_resolve():
    pages = [ROOT / "CONTRIBUTING.md", *ROOT.glob("RELEASE*.md"), *build.HERE.rglob("*.md"), *build.HELP.glob("*.md")]
    missing = []
    for page in pages:
        body = markdown.markdown(page.read_text(encoding="utf-8"), extensions=["tables", "fenced_code"])
        missing.extend((page.name, link) for link in links(body) if not (page.parent / link).exists())
    assert missing == []


def test_html_help_is_self_contained(tmp_path):
    out = tmp_path / "Справка"
    count = build.build(out)
    pages = list(out.rglob("*.html"))
    assert len(pages) == count and (out / "help" / "01-projects.html").is_file()
    for page in pages:
        for link in links(page.read_text(encoding="utf-8")):
            target = (page.parent / link).resolve()
            assert target.is_relative_to(out) and target.is_file() and target.suffix != ".md", (page, link)
