"""The event bus — cross-instance fan-out.

A process singleton wrapping a `PubSubProvider`. Subscribers register an async handler; an
emitted event reaches every handler on every instance.

**Publishing always goes through the transport, even for an event whose only recipients are on
this instance** (ADR-005). The originating instance receives its own event back through the
subscriber path rather than via a local shortcut. One code path for N=1 and N>1 — which means we
cannot ship a fan-out bug that only manifests after a scale-up, the most expensive kind.
"""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable
from typing import Any

from app.core import metrics
from app.core.config import Settings
from app.providers.pubsub import InProcessPubSub, PubSubProvider, build_pubsub

log = logging.getLogger(__name__)

EventHandler = Callable[[dict[str, Any]], Awaitable[None]]


class EventBus:
    def __init__(self, provider: PubSubProvider) -> None:
        self._provider = provider
        self._handlers: list[EventHandler] = []
        self._started = False
        # The in-process transport needs no event loop, so wire it synchronously. That makes
        # publish/deliver work in unit tests and scripts without standing up a lifespan.
        if isinstance(provider, InProcessPubSub):
            provider.attach(self._dispatch)
            self._started = True

    def subscribe(self, handler: EventHandler) -> None:
        self._handlers.append(handler)

    async def start(self) -> None:
        if self._started:
            return
        await self._provider.start(self._dispatch)
        self._started = True

    async def close(self) -> None:
        await self._provider.close()
        self._handlers.clear()
        self._started = False

    async def publish(self, event: dict[str, Any]) -> None:
        metrics.bus_events.labels(event.get("type", "unknown"), "published").inc()
        await self._provider.publish(event)

    async def _dispatch(self, event: dict[str, Any]) -> None:
        metrics.bus_events.labels(event.get("type", "unknown"), "received").inc()
        for handler in self._handlers:
            try:
                await handler(event)
            except Exception:  # noqa: BLE001 — one bad subscriber must not stop the others
                log.warning("bus handler failed", exc_info=True)


_bus: EventBus | None = None


def get_bus() -> EventBus:
    assert _bus is not None, "bus not initialised — call init_bus() first"
    return _bus


def init_bus(settings: Settings) -> EventBus:
    global _bus
    if _bus is None:
        _bus = EventBus(build_pubsub(settings))
    return _bus


async def reset_bus() -> None:
    """Tear the singleton down. Used by the test fixtures between cases."""
    global _bus
    if _bus is not None:
        await _bus.close()
    _bus = None
