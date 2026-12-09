"""Structured JSON logging with a field allowlist.

Only the fields in ``ALLOWED_FIELDS`` are ever written. Anything else attached to a
record (``extra={...}``) is dropped, so request bodies, headers, query strings, IPs,
user identifiers and health data cannot reach logs by accident (AGENTS.md rule 7).
Exception tracebacks are reduced to the exception class name for the same reason.
"""

import json
import logging
import sys
from datetime import UTC, datetime
from typing import Any, TextIO, override

ALLOWED_FIELDS: frozenset[str] = frozenset(
    {"request_id", "method", "route", "status", "duration_ms", "event", "error_type"}
)


class JsonFormatter(logging.Formatter):
    @override
    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "ts": datetime.fromtimestamp(record.created, UTC).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "msg": record.getMessage(),
        }
        for field in ALLOWED_FIELDS:
            value = record.__dict__.get(field)
            if value is not None:
                payload[field] = value
        if record.exc_info and record.exc_info[0] is not None:
            payload["error_type"] = record.exc_info[0].__name__
        return json.dumps(payload, separators=(",", ":"), default=str)


class _FormaHandler(logging.StreamHandler[TextIO]):
    """Marker type so reconfiguring replaces only our own handler."""


def configure_logging(level: str = "INFO") -> None:
    handler = _FormaHandler(sys.stdout)
    handler.setFormatter(JsonFormatter())
    root = logging.getLogger()
    root.handlers[:] = [h for h in root.handlers if not isinstance(h, _FormaHandler)] + [handler]
    root.setLevel(level)
    # Uvicorn's own access log includes client IPs and raw paths; ours replaces it.
    logging.getLogger("uvicorn.access").disabled = True
    # httpx/httpcore log full request URLs (query strings included) at INFO/DEBUG.
    for name in ("httpx", "httpcore"):
        logging.getLogger(name).setLevel(logging.WARNING)
    for name in ("uvicorn", "uvicorn.error"):
        logging.getLogger(name).handlers[:] = []
        logging.getLogger(name).propagate = True
