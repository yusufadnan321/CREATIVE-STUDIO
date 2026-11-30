"""Logging configuration with secret redaction.

All handlers use :class:`RedactingFormatter`, which redacts the *fully formatted*
record (message, arguments and traceback). Secrets are removed in two ways:

1. Exact values registered with :func:`register_secret` (e.g. an API key the user
   just entered) — always redacted.
2. Common key/token patterns (``sk-...``, ``AIza...``, ``Bearer ...``,
   ``api_key=...``) — a safety net for values that were never registered.
"""

from __future__ import annotations

import logging
import logging.handlers
import re
import sys
import threading
from pathlib import Path

LOG_FILE_NAME = "creative_studio.log"
LOG_FORMAT = "%(asctime)s %(levelname)-8s [%(threadName)s] %(name)s: %(message)s"
REDACTED = "[REDACTED]"

_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"\bsk-[A-Za-z0-9_\-]{16,}"),                      # OpenAI / Anthropic style
    re.compile(r"\bAIza[0-9A-Za-z_\-]{30,}"),                      # Google API keys
    re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._\-~+/]{12,}=*"),       # bearer tokens
    re.compile(r"(?i)\b(api[_-]?key|x-api-key|token|secret|password)(\s*[=:]\s*)(['\"]?)[^\s'\",;]{6,}"),
)

_secrets: set[str] = set()
_secrets_lock = threading.Lock()


def register_secret(value: str | None) -> None:
    """Ensure an exact secret value never appears in any log output."""
    if value and len(value) >= 4:
        with _secrets_lock:
            _secrets.add(value)


def unregister_secret(value: str | None) -> None:
    with _secrets_lock:
        _secrets.discard(value or "")


def redact(text: str) -> str:
    with _secrets_lock:
        secrets = sorted(_secrets, key=len, reverse=True)
    for secret in secrets:
        text = text.replace(secret, REDACTED)
    for pattern in _PATTERNS:
        if pattern.groups >= 3:
            text = pattern.sub(lambda m: f"{m.group(1)}{m.group(2)}{m.group(3)}{REDACTED}", text)
        else:
            text = pattern.sub(REDACTED, text)
    return text


class RedactingFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        return redact(super().format(record))


_HANDLER_MARK = "_creative_studio_handler"


def setup_logging(log_dir: Path | None, level: str = "INFO", *, console: bool = True) -> Path | None:
    """Configure the root logger. Safe to call more than once.

    Returns the log file path, or ``None`` if file logging could not be enabled
    (the application still runs; the problem is reported on the console).
    """
    root = logging.getLogger()
    root.setLevel(getattr(logging, level.upper(), logging.INFO))
    for handler in [h for h in root.handlers if getattr(h, _HANDLER_MARK, False)]:
        root.removeHandler(handler)
        handler.close()

    formatter = RedactingFormatter(LOG_FORMAT)
    log_file: Path | None = None

    if log_dir is not None:
        try:
            Path(log_dir).mkdir(parents=True, exist_ok=True)
            log_file = Path(log_dir) / LOG_FILE_NAME
            file_handler = logging.handlers.RotatingFileHandler(
                log_file, maxBytes=1_000_000, backupCount=5, encoding="utf-8"
            )
            _add(root, file_handler, formatter)
        except OSError as exc:
            log_file = None
            print(f"Warning: file logging disabled ({exc})", file=sys.stderr)

    if console and sys.stderr is not None:  # stderr is None in windowed (pythonw) builds
        _add(root, logging.StreamHandler(sys.stderr), formatter)

    return log_file


def _add(root: logging.Logger, handler: logging.Handler, formatter: logging.Formatter) -> None:
    handler.setFormatter(formatter)
    setattr(handler, _HANDLER_MARK, True)
    root.addHandler(handler)
