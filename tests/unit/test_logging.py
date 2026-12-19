"""Tests for structured JSON logging."""

import json
import logging
from pathlib import Path

from app.infrastructure.logging.setup import JsonFormatter, configure_logging


def test_json_formatter_includes_extras_and_exceptions() -> None:
    try:
        raise ValueError("bad")
    except ValueError:
        import sys

        record = logging.getLogger("x").makeRecord(
            "x", logging.ERROR, __file__, 1, "hello %s", ("world",), sys.exc_info(), extra={"state": "ACTIVE"}
        )
    payload = json.loads(JsonFormatter().format(record))
    assert payload["message"] == "hello world"
    assert payload["level"] == "ERROR"
    assert payload["state"] == "ACTIVE"
    assert "ValueError: bad" in payload["exception"]


def test_configure_logging_writes_json_lines(tmp_path: Path) -> None:
    log_file = tmp_path / "logs" / "test.log"
    root = logging.getLogger()
    old_handlers, old_level = list(root.handlers), root.level
    try:
        configure_logging("INFO", log_file, max_bytes=10_000, backup_count=1)
        logging.getLogger("test").info("written")
        for handler in root.handlers:
            handler.flush()
        lines = log_file.read_text(encoding="utf-8").strip().splitlines()
        assert json.loads(lines[-1])["message"] == "written"
    finally:
        for handler in list(root.handlers):
            root.removeHandler(handler)
            handler.close()
        for handler in old_handlers:
            root.addHandler(handler)
        root.setLevel(old_level)
