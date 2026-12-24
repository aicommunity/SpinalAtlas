"""Команда spinalatlas."""
from __future__ import annotations

import sys


def main() -> None:
    from ..core.io import utf8_console
    from .app import app
    utf8_console()
    try:
        app()
    except Exception as e:
        # Ожидаемые отказы показываются одной строкой, остальное — с подробностями
        from ..client.api import ApiError
        from ..client.connections import ConnectError
        if isinstance(e, (ApiError, ConnectError)):
            print(e, file=sys.stderr)
            sys.exit(1)
        raise
