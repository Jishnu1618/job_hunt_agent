"""Redacted local logging helpers that strip secrets, tokens, and email PII."""

from __future__ import annotations

import json
import logging
import re
from pathlib import Path
from typing import Any

_BEARER_RE = re.compile(r"(Bearer\s+)[A-Za-z0-9._~+/=-]+", re.I)
_TOKEN_PREFIX_RE = re.compile(
    r"\b(?:gsk|sk|ghp|gho|AIza)[A-Za-z0-9_-]{8,}\b|AQ\.[A-Za-z0-9._-]{8,}"
)
_QUERY_SECRET_RE = re.compile(r"([?&](?:api_?key|token|secret|password|auth|code)=)[^&\s]+", re.I)
_EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")


def redact_sensitive_text(text: str) -> str:
    """Redact credentials, bearer tokens, secret URL parameters, and emails from log text."""
    redacted = _BEARER_RE.sub(r"\1[REDACTED]", text)
    redacted = _TOKEN_PREFIX_RE.sub("[REDACTED_TOKEN]", redacted)
    redacted = _QUERY_SECRET_RE.sub(r"\1[REDACTED]", redacted)
    redacted = _EMAIL_RE.sub("[REDACTED_EMAIL]", redacted)
    return redacted


class RedactingFormatter(logging.Formatter):
    """Logging formatter that scrubs sensitive values from rendered messages."""

    def format(self, record: logging.LogRecord) -> str:
        rendered = super().format(record)
        return redact_sensitive_text(rendered)


def get_safe_logger(name: str, *, logs_dir: Path | None = None) -> logging.Logger:
    """Return a logger configured with secret/PII redaction and optional local file sink."""
    logger = logging.getLogger(name)
    logger.setLevel(logging.INFO)
    logger.propagate = False

    if not logger.handlers:
        formatter = RedactingFormatter("%(asctime)s %(levelname)s %(name)s %(message)s")
        stream_handler = logging.StreamHandler()
        stream_handler.setFormatter(formatter)
        logger.addHandler(stream_handler)

        if logs_dir is not None:
            logs_dir.mkdir(parents=True, exist_ok=True)
            file_handler = logging.FileHandler(logs_dir / "engine.log", encoding="utf-8")
            file_handler.setFormatter(formatter)
            logger.addHandler(file_handler)

    return logger


def format_safe_event(event: str, **fields: Any) -> str:
    """Serialize structured counts/timings/redacted errors without prompt or PII payloads."""
    sanitized: dict[str, Any] = {"event": event}
    for key, value in fields.items():
        if isinstance(value, str):
            sanitized[key] = redact_sensitive_text(value)
        else:
            sanitized[key] = value
    return json.dumps(sanitized, sort_keys=True, default=str)
