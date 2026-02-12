"""Structured logging for the marketdata package.

Usage:
    from marketdata.core.logging import get_logger
    logger = get_logger(__name__)
    logger.info("Fetched 500 price records")
"""

import logging
import sys
from logging.handlers import RotatingFileHandler
from pathlib import Path

_CONFIGURED = False
LOG_DIR = Path("logs")
LOG_FORMAT = "%(asctime)s | %(levelname)-8s | %(name)-30s | %(message)s"
DATE_FORMAT = "%Y-%m-%d %H:%M:%S"


def _configure_root() -> None:
    """Configure root logger once with console + rotating file handlers."""
    global _CONFIGURED
    if _CONFIGURED:
        return

    LOG_DIR.mkdir(exist_ok=True)

    root = logging.getLogger("marketdata")
    root.setLevel(logging.DEBUG)

    # Console handler (INFO+)
    console = logging.StreamHandler(sys.stdout)
    console.setLevel(logging.INFO)
    console.setFormatter(logging.Formatter(LOG_FORMAT, datefmt=DATE_FORMAT))
    root.addHandler(console)

    # Rotating file handler (DEBUG+)
    file_handler = RotatingFileHandler(
        LOG_DIR / "marketdata.log",
        maxBytes=10 * 1024 * 1024,  # 10 MB
        backupCount=5,
    )
    file_handler.setLevel(logging.DEBUG)
    file_handler.setFormatter(logging.Formatter(LOG_FORMAT, datefmt=DATE_FORMAT))
    root.addHandler(file_handler)

    _CONFIGURED = True


def get_logger(name: str) -> logging.Logger:
    """Return a namespaced logger under the marketdata hierarchy."""
    _configure_root()
    return logging.getLogger(f"marketdata.{name}")
