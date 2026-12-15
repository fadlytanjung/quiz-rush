"""Per-request context carried in contextvars.

The request id has to appear on every log line (F8 AC-2) without every function signature
growing a `request_id` parameter. A contextvar gives us that: middleware sets it, the log filter
reads it, and asyncio propagates it into every task the request spawns.
"""

from __future__ import annotations

from contextvars import ContextVar

_request_id: ContextVar[str] = ContextVar("request_id", default="-")
_session_id: ContextVar[str] = ContextVar("session_id", default="-")


def set_request_id(value: str) -> None:
    _request_id.set(value)


def get_request_id() -> str:
    return _request_id.get()


def set_session_id(value: str) -> None:
    """Set on a WebSocket connection so every line from that socket names its quiz — the natural
    unit of a support request is one session (docs/06 §3)."""
    _session_id.set(value)


def get_session_id() -> str:
    return _session_id.get()
