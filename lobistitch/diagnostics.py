"""Local, bounded diagnostic logging for recoverable support cases."""

from __future__ import annotations

import logging
from logging.handlers import RotatingFileHandler
from pathlib import Path

from .identity import local_data_directory


def log_directory() -> Path:
    return local_data_directory() / "logs"


def configure_logging() -> Path | None:
    """Configure a small local rotating log; never prevent application startup."""
    root = logging.getLogger("lobistitch")
    if any(getattr(handler, "_lobistitch", False) for handler in root.handlers):
        handler = next(handler for handler in root.handlers if getattr(handler, "_lobistitch", False))
        return Path(handler.baseFilename)  # type: ignore[attr-defined]
    try:
        directory = log_directory()
        directory.mkdir(parents=True, exist_ok=True)
        path = directory / "lobistitch.log"
        handler = RotatingFileHandler(path, maxBytes=1_000_000, backupCount=3, encoding="utf-8")
        handler._lobistitch = True  # type: ignore[attr-defined]
        handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
        root.setLevel(logging.INFO)
        root.addHandler(handler)
        return path
    except OSError:
        return None
