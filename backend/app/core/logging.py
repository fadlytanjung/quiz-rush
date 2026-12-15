"""Structured logging (docs/06 §3).

JSON to stdout in production — Cloud Logging ingests that as structured fields with no agent and
no parsing rules. Human-readable locally, because a JSON blob per line is miserable to read
while developing.

Every line carries `request_id` and, on the realtime path, `session_id`. Both come from
contextvars, so no function signature has to carry them.
"""

from __future__ import annotations

import json
import logging
import sys
from typing import Any

from app.core.context import get_request_id, get_session_id

# Attributes LogRecord always has; anything else was passed via `extra=` and is ours to emit.
_STANDARD = frozenset(
    logging.LogRecord("", 0, "", 0, "", (), None).__dict__.keys()
    | {"asctime", "message", "taskName"}
)

# Cloud Logging reads `severity`, not `level`.
_SEVERITY = {
    "DEBUG": "DEBUG",
    "INFO": "INFO",
    "WARNING": "WARNING",
    "ERROR": "ERROR",
    "CRITICAL": "CRITICAL",
}


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "timestamp": self.formatTime(record, "%Y-%m-%dT%H:%M:%S.%03dZ"),
            "severity": _SEVERITY.get(record.levelname, record.levelname),
            "message": record.getMessage(),
            "logger": record.name,
            "request_id": get_request_id(),
        }
        session_id = get_session_id()
        if session_id != "-":
            payload["session_id"] = session_id

        for key, value in record.__dict__.items():
            if key not in _STANDARD and not key.startswith("_"):
                payload[key] = value

        if record.exc_info:
            payload["exception"] = self.formatException(record.exc_info)

        return json.dumps(payload, default=str)


class ConsoleFormatter(logging.Formatter):
    """Local dev: one readable line, with the `extra=` fields appended as key=value."""

    def format(self, record: logging.LogRecord) -> str:
        stamp = self.formatTime(record, "%H:%M:%S")
        base = f"{stamp} {record.levelname:<7} {record.name:<28} {record.getMessage()}"
        extras = {
            k: v for k, v in record.__dict__.items() if k not in _STANDARD and not k.startswith("_")
        }
        rid = get_request_id()
        if rid != "-":
            extras["rid"] = rid[:8]
        if extras:
            base += "  " + " ".join(f"{k}={v}" for k, v in extras.items())
        if record.exc_info:
            base += "\n" + self.formatException(record.exc_info)
        return base


def configure_logging(*, level: str = "INFO", json_output: bool = False) -> None:
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(JsonFormatter() if json_output else ConsoleFormatter())

    root = logging.getLogger()
    root.handlers.clear()
    root.addHandler(handler)
    root.setLevel(level.upper())

    # uvicorn duplicates access logs we already produce in middleware, with none of the context.
    logging.getLogger("uvicorn.access").disabled = True
    logging.getLogger("uvicorn.error").propagate = True
