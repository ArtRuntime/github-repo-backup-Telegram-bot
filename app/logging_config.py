"""Structured logging configuration with secret redaction."""

from __future__ import annotations

import logging
import re
import sys
from typing import Iterable


class SensitiveDataFilter(logging.Filter):
    """Redact sensitive tokens, session strings, and credentials from logs."""

    _PATTERNS: list[tuple[re.Pattern[str], str]] = [
        # Telegram bot token: 123456789:ABCdef...
        (re.compile(r"\b\d{6,12}:[A-Za-z0-9_-]{30,}\b"), "[REDACTED_BOT_TOKEN]"),
        # MongoDB URI credentials: mongodb+srv://user:pass@host
        (re.compile(r"(mongodb(?:\+srv)?://[^:]+:)[^@]+(@)"), r"\1[REDACTED]\2"),
        # GitHub tokens
        (re.compile(r"\b(?:ghp|gho|ghu|ghs|ghr|github_pat)_[A-Za-z0-9_]{20,}\b"), "[REDACTED_GH_TOKEN]"),
        # Long base64-like strings that could be Kurigram session strings (150+ chars)
        (re.compile(r"\b[A-Za-z0-9_=-]{150,}\b"), "[REDACTED_SESSION]"),
    ]

    def __init__(self, extra_secrets: Iterable[str] = ()) -> None:
        super().__init__()
        self._extra_secrets = [s for s in extra_secrets if s and len(s) >= 8]

    def filter(self, record: logging.LogRecord) -> bool:
        msg = record.getMessage()
        for secret in self._extra_secrets:
            if secret in msg:
                msg = msg.replace(secret, "[REDACTED]")
        for pattern, replacement in self._PATTERNS:
            msg = pattern.sub(replacement, msg)
        record.msg = msg
        record.args = ()
        return True


def setup_logging(level: str = "INFO", extra_secrets: Iterable[str] = ()) -> None:
    """Configure root logger with redaction filter."""
    numeric_level = getattr(logging, level.upper(), logging.INFO)
    handler = logging.StreamHandler(sys.stdout)
    handler.setLevel(numeric_level)
    formatter = logging.Formatter(
        fmt="%(asctime)s | %(levelname)-8s | %(name)s | %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )
    handler.setFormatter(formatter)
    handler.addFilter(SensitiveDataFilter(extra_secrets=extra_secrets))

    root = logging.getLogger()
    root.handlers.clear()
    root.setLevel(numeric_level)
    root.addHandler(handler)

    # Reduce noise from third-party libraries
    logging.getLogger("pyrogram").setLevel(logging.WARNING)
    logging.getLogger("pymongo").setLevel(logging.WARNING)
    logging.getLogger("uvicorn.access").setLevel(logging.WARNING)
