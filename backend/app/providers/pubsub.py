"""Cross-instance event transport.

Two implementations behind one interface (ADR-007):

- `InProcessPubSub` — delivers to the same process. Correct for a single instance, and it is
  what the test suite runs against. Not a test double: it is production code on the
  single-instance path.
- `RedisPubSub` — a Redis pub/sub channel. Every instance subscribes, so an event published
  anywhere reaches every instance.

Redis pub/sub is at-most-once, and that is *correct* for this payload: every frame is a full
snapshot, so a dropped message is repaired by the next tick ~150 ms later. Paying for a durable
broker would buy a guarantee we do not need (docs/05 §6.1).
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
from collections.abc import Awaitable, Callable
from typing import Any, Protocol

import orjson

from app.core import metrics
from app.core.config import Settings
from app.providers.redis import get_redis

log = logging.getLogger(__name__)

EventHandler = Callable[[dict[str, Any]], Awaitable[None]]


class PubSubProvider(Protocol):
    async def start(self, handler: EventHandler) -> None: ...
    async def publish(self, event: dict[str, Any]) -> None: ...
    async def close(self) -> None: ...


class InProcessPubSub:
    """Single-process transport: publish hands straight to the handler."""

    def __init__(self) -> None:
        self._handler: EventHandler | None = None

    def attach(self, handler: EventHandler) -> None:
        """Wire the handler synchronously.

        The in-process transport needs no event loop, so attaching without an awaited `start()`
        lets unit tests and scripts publish without standing up a lifespan.
        """
        self._handler = handler

    async def start(self, handler: EventHandler) -> None:
        self._handler = handler

    async def publish(self, event: dict[str, Any]) -> None:
        if self._handler is None:
            return
        await self._handler(event)

    async def close(self) -> None:
        self._handler = None


class RedisPubSub:
    """Redis-backed transport with a self-healing subscriber loop."""

    def __init__(self, channel: str) -> None:
        self._channel = channel
        self._task: asyncio.Task[None] | None = None
        self._pubsub: Any = None
        self._closing = False

    async def start(self, handler: EventHandler) -> None:
        client = get_redis()
        if client is None:
            raise RuntimeError("redis client not initialised")
        self._pubsub = client.pubsub(ignore_subscribe_messages=True)
        await self._pubsub.subscribe(self._channel)
        self._task = asyncio.create_task(self._listen(handler), name="pubsub-listen")
        log.info("redis pubsub subscribed", extra={"channel": self._channel})

    async def publish(self, event: dict[str, Any]) -> None:
        client = get_redis()
        if client is None:
            return
        try:
            await client.publish(self._channel, orjson.dumps(event).decode())
        except Exception:  # noqa: BLE001 — a failed publish must not fail the answer that caused it
            log.warning("pubsub publish failed", exc_info=True)
            metrics.redis_operations.labels("publish", "error").inc()

    async def _listen(self, handler: EventHandler) -> None:
        """Read forever, reconnecting with backoff.

        A silently dead subscription is the nastiest failure mode in this design — the instance
        keeps serving traffic and looks healthy while its participants' leaderboards freeze. The
        `quiz_bus_events_total` published-vs-received ratio is what surfaces it (docs/06 §2.4).
        """
        backoff = 0.5
        while not self._closing:
            try:
                async for message in self._pubsub.listen():
                    if message is None or message.get("type") != "message":
                        continue
                    try:
                        event = orjson.loads(message["data"])
                    except (orjson.JSONDecodeError, KeyError, TypeError):
                        log.warning("undecodable bus message dropped")
                        continue
                    await handler(event)
                backoff = 0.5
            except asyncio.CancelledError:
                raise
            except Exception:  # noqa: BLE001
                if self._closing:
                    return
                log.warning("pubsub listener failed; reconnecting", exc_info=True)
                await asyncio.sleep(backoff)
                backoff = min(backoff * 2, 30.0)
                with contextlib.suppress(Exception):
                    await self._pubsub.subscribe(self._channel)

    async def close(self) -> None:
        self._closing = True
        if self._task is not None:
            self._task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._task
        if self._pubsub is not None:
            with contextlib.suppress(Exception):
                await self._pubsub.aclose()


def build_pubsub(settings: Settings) -> PubSubProvider:
    if settings.redis_enabled and get_redis() is not None:
        return RedisPubSub(settings.key("events"))
    return InProcessPubSub()
