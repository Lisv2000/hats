from __future__ import annotations

import json
import logging
from pathlib import Path

from hats.core.logging import Redactor, log_event, setup_logging


def test_redactor_masks_secret_and_bearer() -> None:
    red = Redactor("super-secret-token")
    text = red("token=super-secret-token Authorization: Bearer abc.def")
    assert "super-secret-token" not in text
    assert "abc.def" not in text
    assert "***" in text


def test_json_log_file_contains_structured_fields(tmp_path: Path) -> None:
    log_file = tmp_path / "hats.log"
    logger = setup_logging(level="INFO", log_file=log_file, service="hats-test", secret_token="tok-123")
    log_event(logger, "config.loaded", mode="PAPER", version="abc123")
    logger.info("connected with token tok-123 and Bearer zzz")

    lines = log_file.read_text(encoding="utf-8").strip().splitlines()
    assert len(lines) >= 2
    first = json.loads(lines[0])
    assert first["msg"] == "config.loaded"
    assert first["fields"]["mode"] == "PAPER"
    assert first["service"] == "hats-test"
    assert first["ts"].endswith("Z")

    second = json.loads(lines[1])
    assert "tok-123" not in second["msg"]
    assert "zzz" not in second["msg"]


def test_logger_handlers_are_not_duplicated(tmp_path: Path) -> None:
    log_file = tmp_path / "hats.log"
    setup_logging(level="INFO", log_file=log_file)
    logger = setup_logging(level="INFO", log_file=log_file)
    assert len(logger.handlers) == 2  # stream + file
    assert logging.getLogger("hats") is logger
