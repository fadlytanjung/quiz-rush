"""Redis client lifecycle.

One client per process, created at startup. Redis is *derived* state (ADR-004): if it is
unreachable the app degrades rather than fails, so `get_redis()` returning `None` is an ordinary
state that callers handle, not an error.
"""

from __future__ import annotations

import logging
from typing import Any

from app.core.config import Settings

log = logging.getLogger(__name__)

# The client is typed `Any` on purpose: every consumer goes through the narrow surface used in
# `repositories/leaderboard_repo.py` and `providers/pubsub.py`, and keeping redis-py's types out
# of the rest of the app is what makes the provider swappable (ADR-007).
_client: Any = None


async def init_redis(settings: Settings) -> Any:
    """Connect, or return None and let the app run degraded.

    A failure here is deliberately not fatal. Redis being down should cost us cross-instance
    fan-out and a fast leaderboard, never the ability to serve a quiz (docs/05 §5.4).
    """
    global _client
    if _client is not None:
        return _client
    if not settings.redis_enabled:
        log.info("redis disabled — using in-process leaderboard and bus")
        return None

    from redis.asyncio import Redis

    client = Redis.from_url(
        settings.redis_url,
        encoding="utf-8",
        decode_responses=True,
        socket_keepalive=True,
        # Bounded so a dead Redis fails fast instead of stalling a request for a minute.
        socket_connect_timeout=5,
        socket_timeout=5,
        health_check_interval=30,
        retry_on_timeout=True,
    )
    try:
        await client.ping()
    except Exception:  # noqa: BLE001 — degrade, never block startup
        log.warning("redis unreachable at startup; running degraded", exc_info=True)
        await client.aclose()
        return None

    _client = client
    log.info("redis connected")
    return _client


def get_redis() -> Any:
    return _client


async def close_redis() -> None:
    global _client
    if _client is not None:
        await _client.aclose()
        _client = None


async def redis_healthy() -> bool:
    if _client is None:
        return False
    try:
        await _client.ping()
        return True
    except Exception:  # noqa: BLE001
        return False
