"""F2 AC-3 — the event bus, including cross-instance delivery."""

from __future__ import annotations

import asyncio
import os
import uuid

import pytest

from app.core.config import get_settings
from app.providers.pubsub import InProcessPubSub, RedisPubSub
from app.realtime.bus import EventBus
from app.realtime.hub import Hub
from app.schemas.realtime import BusEventType


async def test_publish_reaches_subscribers() -> None:
    received: list[dict] = []

    bus = EventBus(InProcessPubSub())
    bus.subscribe(_collector(received))
    await bus.publish({"type": "test", "session_id": str(uuid.uuid4())})

    assert len(received) == 1
    assert received[0]["type"] == "test"


def _collector(sink: list[dict]):
    async def handler(event: dict) -> None:
        sink.append(event)

    return handler


async def test_publisher_receives_its_own_event() -> None:
    """ADR-005: there is no local shortcut — the publisher gets its event back via the transport.

    One code path for N=1 and N>1, so a fan-out bug cannot hide until the first scale-up.
    """
    received: list[dict] = []
    bus = EventBus(InProcessPubSub())
    bus.subscribe(_collector(received))

    await bus.publish({"type": BusEventType.SCORE_CHANGED, "session_id": str(uuid.uuid4())})
    assert len(received) == 1


async def test_one_failing_subscriber_does_not_block_others() -> None:
    """A bad handler must not silence the rest — an isolated failure, not a cascade."""
    good: list[dict] = []

    async def bad(_: dict) -> None:
        raise RuntimeError("subscriber exploded")

    bus = EventBus(InProcessPubSub())
    bus.subscribe(bad)
    bus.subscribe(_collector(good))

    await bus.publish({"type": "test", "session_id": str(uuid.uuid4())})
    assert len(good) == 1


async def test_hub_marks_dirty_on_score_changed(settings) -> None:
    """`score_changed` is the one event that does not broadcast directly — it coalesces."""
    hub = Hub(settings)
    session_id = uuid.uuid4()

    # Give the hub a room, or mark_dirty correctly ignores the session.
    from app.realtime.hub import Connection
    from tests.test_hub import FakeSocket

    connection = Connection(
        FakeSocket(), participant_id=uuid.uuid4(), session_id=session_id, queue_size=10
    )
    hub.register(connection)
    try:
        await hub.handle_bus_event(
            {"type": BusEventType.SCORE_CHANGED, "session_id": str(session_id)}
        )
        assert session_id in hub._dirty  # noqa: SLF001
    finally:
        await hub.unregister(connection)


async def test_hub_ignores_malformed_events(settings) -> None:
    """A junk event on the bus must be dropped, not raised."""
    hub = Hub(settings)
    await hub.handle_bus_event({"type": "score_changed"})  # no session_id
    await hub.handle_bus_event({"session_id": "not-a-uuid"})
    assert hub._dirty == {}  # noqa: SLF001


@pytest.mark.redis
async def test_cross_instance_delivery() -> None:
    """F2 AC-3 / F6 AC-4: an event published by instance A reaches instance B.

    Two EventBus objects over one Redis channel stand in for two processes — the only thing a
    second process would add is a second OS boundary, and the delivery path is identical.
    """
    url = os.environ.get("REDIS_URL", "redis://localhost:6380/0")
    try:
        from redis.asyncio import Redis

        client = Redis.from_url(url, decode_responses=True, socket_connect_timeout=1)
        await client.ping()
    except Exception:  # noqa: BLE001
        pytest.skip("no redis available")

    import app.providers.redis as redis_provider

    redis_provider._client = client  # noqa: SLF001 — inject the shared client

    get_settings.cache_clear()
    settings = get_settings()
    channel = settings.key("test-events", uuid.uuid4().hex[:8])

    instance_a = EventBus(RedisPubSub(channel))
    instance_b = EventBus(RedisPubSub(channel))

    got_a: list[dict] = []
    got_b: list[dict] = []
    instance_a.subscribe(_collector(got_a))
    instance_b.subscribe(_collector(got_b))

    await instance_a.start()
    await instance_b.start()
    try:
        await asyncio.sleep(0.2)  # let both subscriptions settle

        session_id = str(uuid.uuid4())
        await instance_a.publish({"type": BusEventType.SCORE_CHANGED, "session_id": session_id})

        deadline = asyncio.get_running_loop().time() + 3.0
        while asyncio.get_running_loop().time() < deadline and not (got_a and got_b):
            await asyncio.sleep(0.05)

        # B received an event it never published — that is the cross-instance property.
        assert got_b, "instance B never received instance A's event"
        assert got_b[0]["session_id"] == session_id
        # And A received its own back through the transport (ADR-005).
        assert got_a, "the publishing instance did not receive its own event"
    finally:
        await instance_a.close()
        await instance_b.close()
        redis_provider._client = None  # noqa: SLF001
        await client.aclose()
