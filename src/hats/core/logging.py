"""Structured JSON logging with secret redaction.

Every record is a single JSON line: {"ts": "...Z", "level": "...", "logger": "...",
"msg": "...", optional "fields": {...}}. Log files are rotated by size.
"""

from __future__ import annotations

import json
import logging
import re
import sys
from datetime import UTC, datetime
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Any

_BEARER_RE = re.compile(r"(?i)bearer\s+\S+")
_KV_SECRET_RE = re.compile(r"(?i)\b(token|authorization|password|secret)\b\s*[:=]\s*\S+")

_MAX_BYTES = 5_000_000
_BACKUP_COUNT = 3


class Redactor:
    """Replaces known secret values and common secret patterns in text."""

    def __init__(self, secret_token: str | None = None) -> None:
        self._secret = secret_token or ""

    def __call__(self, text: str) -> str:
        out = text
        if self._secret:
            out = out.replace(self._secret, "***")
        out = _BEARER_RE.sub("Bearer ***", out)
        out = _KV_SECRET_RE.sub(lambda m: f"{m.group(1)}=***", out)
        return out


class JsonFormatter(logging.Formatter):
    def __init__(self, service: str, redactor: Redactor) -> None:
        super().__init__()
        self._service = service
        self._redactor = redactor

    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "ts": datetime.now(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z"),
            "level": record.levelname,
            "logger": record.name,
            "service": self._service,
            "msg": self._redactor(record.getMessage()),
        }
        extra = getattr(record, "fields", None)
        if isinstance(extra, dict):
            payload["fields"] = {str(k): self._redactor(str(v)) for k, v in extra.items()}
        if record.exc_info:
            payload["exc"] = self._redactor(self.formatException(record.exc_info))
        return json.dumps(payload, ensure_ascii=False)


def setup_logging(
    level: str = "INFO",
    log_file: str | Path | None = None,
    service: str = "hats",
    secret_token: str | None = None,
) -> logging.Logger:
    """Configure the 'hats' logger: JSON to stderr and (optionally) a rotating file."""
    logger = logging.getLogger("hats")
    logger.setLevel(getattr(logging, level.upper(), logging.INFO))
    logger.propagate = False
    for handler in list(logger.handlers):
        logger.removeHandler(handler)
        handler.close()

    formatter = JsonFormatter(service=service, redactor=Redactor(secret_token))

    stream = logging.StreamHandler(stream=sys.stderr)
    stream.setFormatter(formatter)
    logger.addHandler(stream)

    if log_file is not None:
        path = Path(log_file)
        path.parent.mkdir(parents=True, exist_ok=True)
        file_handler = RotatingFileHandler(path, maxBytes=_MAX_BYTES, backupCount=_BACKUP_COUNT, encoding="utf-8")
        file_handler.setFormatter(formatter)
        logger.addHandler(file_handler)

    return logger


def log_event(logger: logging.Logger, event: str, **fields: Any) -> None:
    """Emit a structured event: msg=event plus an explicit fields mapping."""
    logger.info(event, extra={"fields": fields})


def get_logger(name: str = "hats") -> logging.Logger:
    return logging.getLogger(name)
