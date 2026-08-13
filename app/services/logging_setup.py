from __future__ import annotations

import logging
from logging.handlers import RotatingFileHandler

from app.config.settings import logs_dir


def configure_logging() -> None:
    path = logs_dir() / "companion.log"
    handler = RotatingFileHandler(path, maxBytes=1_000_000, backupCount=3, encoding="utf-8")
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    root = logging.getLogger()
    root.setLevel(logging.INFO)
    root.addHandler(handler)
