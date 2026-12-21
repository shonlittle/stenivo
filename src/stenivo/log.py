"""Logging: JSON lines, secret redaction, and opt-in conversation content.

Privacy rules (see CLAUDE.md):
- Secrets are scrubbed from every record, whatever the call site did.
- Conversation content (transcripts, notes, prompts, model output) must be
  passed through :func:`content`, which hides it unless
  ``STENIVO_LOG_CONTENT=true``.
"""

from __future__ import annotations

import json
import logging
import re
from collections.abc import Iterable
from datetime import UTC, datetime
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Any

REDACTED = "[REDACTED]"

# Provider key shapes and bearer headers, in case a secret was not registered.
_SECRET_PATTERNS = (
    re.compile(r"sk-ant-[A-Za-z0-9_\-]{8,}"),
    re.compile(r"\bsk-[A-Za-z0-9_\-]{16,}"),
    re.compile(r"(?i)(bearer\s+)[A-Za-z0-9._\-~+/]{8,}=*"),
    re.compile(r"(?i)(x-api-key[\"']?\s*[:=]\s*[\"']?)[A-Za-z0-9._\-]{8,}"),
)

_STANDARD_ATTRS = frozenset(
    vars(logging.LogRecord("", 0, "", 0, "", None, None)).keys()
    | {"message", "asctime", "color_message"}  # uvicorn's ANSI duplicate of msg
)

_log_content = False
# Secrets learned at runtime (e.g. a key saved in Settings); redacted everywhere.
_registered: set[str] = set()


def register_secret(value: str) -> None:
    """Redact ``value`` from all future log records."""
    if len(value) >= 6:
        _registered.add(value)


def redact(text: str, secrets: Iterable[str] = ()) -> str:
    """Replace known secret values and secret-shaped strings."""
    for secret in secrets:
        if secret:
            text = text.replace(secret, REDACTED)
    for pattern in _SECRET_PATTERNS:
        text = pattern.sub(
            lambda m: (m.group(1) if m.groups() else "") + REDACTED,
            text,
        )
    return text


def content(text: str | None) -> str:
    """Conversation text for a log message: shown only when content logging is on."""
    if text is None:
        return "<none>"
    if _log_content:
        return text
    return f"<{len(text)} chars hidden>"


class RedactionFilter(logging.Filter):
    """Scrub secrets from the message, arguments and extra fields of a record."""

    def __init__(self, secrets: Iterable[str] = ()) -> None:
        super().__init__()
        self._secrets = [s for s in secrets if s]

    def filter(self, record: logging.LogRecord) -> bool:
        secrets = [*self._secrets, *_registered]
        record.msg = redact(record.getMessage(), secrets)
        record.args = None
        if record.exc_info and not record.exc_text:
            record.exc_text = logging.Formatter().formatException(record.exc_info)
        if record.exc_text:
            record.exc_text = redact(record.exc_text, secrets)
        record.exc_info = None
        for key, value in list(vars(record).items()):
            if key not in _STANDARD_ATTRS and isinstance(value, str):
                setattr(record, key, redact(value, secrets))
        return True


class JsonFormatter(logging.Formatter):
    """One JSON object per line; extra fields are included as keys."""

    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "ts": datetime.fromtimestamp(record.created, UTC).isoformat(timespec="milliseconds"),
            "level": record.levelname,
            "logger": record.name,
            "msg": record.getMessage(),
        }
        for key, value in vars(record).items():
            if key not in _STANDARD_ATTRS:
                payload[key] = value
        if record.exc_text:
            payload["exc"] = record.exc_text
        return json.dumps(payload, default=str, ensure_ascii=False)


#: Libraries whose DEBUG/INFO output can contain meeting content (SQL with
#: parameters, HTTP request bodies). Held at WARNING unless content logging is on.
CONTENT_BEARING_LOGGERS = (
    "aiosqlite",
    "sqlalchemy.engine",
    "anthropic",
    "httpx",
    "httpx2",
    "httpcore",
    "mcp",  # the MCP SDK can log tool arguments (M21)
)


def configure_logging(
    *,
    level: str,
    log_content: bool,
    secrets: Iterable[str],
    log_dir: Path | None,
) -> None:
    """Install handlers on the root logger. Safe to call more than once."""
    global _log_content
    _log_content = log_content

    redaction = RedactionFilter(secrets)
    formatter = JsonFormatter()
    handlers: list[logging.Handler] = [logging.StreamHandler()]
    if log_dir is not None:
        handlers.append(
            RotatingFileHandler(
                log_dir / "stenivo.log", maxBytes=5_000_000, backupCount=3, encoding="utf-8"
            )
        )

    root = logging.getLogger()
    for existing in list(root.handlers):
        if getattr(existing, "_stenivo", False):
            root.removeHandler(existing)
            existing.close()
    for handler in handlers:
        handler.addFilter(redaction)
        handler.setFormatter(formatter)
        handler._stenivo = True  # type: ignore[attr-defined]
        root.addHandler(handler)
    root.setLevel(level)
    quiet = None if log_content else max(logging.WARNING, logging.getLevelNamesMapping()[level])
    for name in CONTENT_BEARING_LOGGERS:
        logging.getLogger(name).setLevel(quiet if quiet is not None else logging.NOTSET)

    if log_content:
        logging.getLogger(__name__).warning(
            "Content logging is ON: transcripts and notes will appear in logs"
        )
