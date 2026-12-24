"""Команда spinalatlas."""
from __future__ import annotations


def main() -> None:
    from ..core.io import utf8_console
    from .app import app
    utf8_console()
    app()
