"""
Centralized JSON logging via structlog.
"""
import logging
import re
from typing import Any

import structlog


_REDACTION_PATTERNS = [
    (re.compile(r"(auth_token=)[^&\s]+", re.IGNORECASE), r"\1***REDACTED***"),
    (re.compile(r"(signature=)[^&\s]+", re.IGNORECASE), r"\1***REDACTED***"),
    (re.compile(r"(X-MBX-APIKEY['\"]?\s*[:=]\s*['\"]?)[^'\",\s]+", re.IGNORECASE), r"\1***REDACTED***"),
    (re.compile(r"(api[_-]?key['\"]?\s*[:=]\s*['\"]?)[^'\",\s]+", re.IGNORECASE), r"\1***REDACTED***"),
    (re.compile(r"(secret['\"]?\s*[:=]\s*['\"]?)[^'\",\s]+", re.IGNORECASE), r"\1***REDACTED***"),
]


def _redact(value: Any) -> Any:
    if isinstance(value, str):
        redacted = value
        for pattern, replacement in _REDACTION_PATTERNS:
            redacted = pattern.sub(replacement, redacted)
        return redacted
    if isinstance(value, dict):
        return {k: _redact(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_redact(v) for v in value]
    return value


def redact_sensitive_processor(_logger: Any, _method_name: str, event_dict: dict) -> dict:
    return {k: _redact(v) for k, v in event_dict.items()}


def configure_logging(debug: bool = False) -> None:
    """Configure structured JSON logs and noise levels."""
    level = logging.DEBUG if debug else logging.INFO
    shared_processors = [
        structlog.stdlib.add_log_level,
        structlog.stdlib.add_logger_name,
        structlog.processors.TimeStamper(fmt="iso", utc=True),
        structlog.processors.StackInfoRenderer(),
        structlog.processors.format_exc_info,
        redact_sensitive_processor,
    ]

    formatter = structlog.stdlib.ProcessorFormatter(
        processor=structlog.processors.JSONRenderer(),
        foreign_pre_chain=shared_processors,
    )

    handler = logging.StreamHandler()
    handler.setFormatter(formatter)
    handler.setLevel(level)

    root = logging.getLogger()
    root.handlers.clear()
    root.setLevel(level)
    root.addHandler(handler)

    structlog.configure(
        processors=[
            structlog.stdlib.filter_by_level,
            structlog.stdlib.PositionalArgumentsFormatter(),
            *shared_processors,
            structlog.stdlib.ProcessorFormatter.wrap_for_formatter,
        ],
        context_class=dict,
        logger_factory=structlog.stdlib.LoggerFactory(),
        wrapper_class=structlog.stdlib.BoundLogger,
        cache_logger_on_first_use=True,
    )

    logging.getLogger("app").setLevel(level)
    logging.getLogger("ccxt.base.exchange").setLevel(logging.WARNING)
    logging.getLogger("urllib3.connectionpool").setLevel(logging.WARNING)
    logging.getLogger("httpcore").setLevel(logging.WARNING)
    logging.getLogger("httpx").setLevel(logging.INFO if debug else logging.WARNING)
    logging.getLogger("apscheduler").setLevel(logging.INFO if debug else logging.WARNING)
    logging.getLogger("asyncio").setLevel(logging.WARNING)
