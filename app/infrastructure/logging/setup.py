"""Structured logging setup (standard library ``logging`` only).

* Console: short human-readable lines for development.
* File:    one JSON object per line (``data/logs/optimus.log``), rotated by size.

Every module gets its logger with ``logging.getLogger(__name__)``; this module
only configures *where* those messages go. Call ``configure_logging`` once,
at startup, from bootstrap.
"""

from __future__ import annotations

import json
import logging
import sys
from datetime import datetime, timezone
from logging.handlers import RotatingFileHandler
from pathlib import Path

# Attributes every LogRecord has; anything else was passed via ``extra=`` and is kept.
_STANDARD_ATTRS = set(vars(logging.makeLogRecord({}))) | {"message", "asctime"}


class JsonFormatter(logging.Formatter):
    """Formats a log record as a single JSON line."""

    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, object] = {
            "time": datetime.fromtimestamp(record.created, tz=timezone.utc).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "thread": record.threadName,
            "message": record.getMessage(),
        }
        # Structured extras, e.g. logger.info("x", extra={"state": "ACTIVE"})
        for key, value in vars(record).items():
            if key not in _STANDARD_ATTRS:
                payload[key] = value if isinstance(value, (str, int, float, bool, type(None))) else repr(value)
        if record.exc_info:
            payload["exception"] = self.formatException(record.exc_info)
        return json.dumps(payload, ensure_ascii=False)


def configure_logging(level: str, log_file: Path, max_bytes: int, backup_count: int) -> None:
    """Configure the root logger. Safe to call more than once (replaces old handlers)."""
    log_file.parent.mkdir(parents=True, exist_ok=True)

    root = logging.getLogger()
    for handler in list(root.handlers):
        root.removeHandler(handler)
        handler.close()
    root.setLevel(level.upper())

    console = logging.StreamHandler(sys.stderr)
    console.setFormatter(
        logging.Formatter("%(asctime)s %(levelname)-8s %(name)s: %(message)s", "%H:%M:%S")
    )
    root.addHandler(console)

    file_handler = RotatingFileHandler(
        log_file, maxBytes=max_bytes, backupCount=backup_count, encoding="utf-8"
    )
    file_handler.setFormatter(JsonFormatter())
    root.addHandler(file_handler)

    logging.getLogger(__name__).debug("Logging configured: level=%s file=%s", level, log_file)
