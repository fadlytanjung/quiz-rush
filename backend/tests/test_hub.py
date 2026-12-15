"""F7 — backpressure and connection hygiene, against the Hub in isolation.

These use a fake socket rather than a real one, because the behaviour under test is what happens
when a socket is *slow* — and a real socket in a test is always fast.
"""

from __future__ import annotations

import asyncio
import uuid

import orjson
import pytest

from app.core.config import get_settings
from app.realtime.hub import Connection, Hub, LeaderboardRender
from app.schemas.quiz import LeaderboardEntry


class FakeSocket:
    """A socket whose write speed the test controls."""

    def __init__(self, *, delay: float = 0.0) -> None:
        self.sent: list[dict] = []
        self.delay = delay
        self.closed = False

    async def send_text(self, payload: str) -> None:
        if self.delay:
            await asyncio.sleep(self.delay)
        if self.closed:
            raise ConnectionError("socket closed")
        self.sent.append(orjson.loads(payload))


@pytest.fixture
def hub(settings):
    return Hub(settings)


def _connection(hub_settings, *, delay: float = 0.0, session_id=None, participant_id=None):
    socket = FakeSocket(delay=delay)
    connection = Connection(
        socket,
        participant_id=participant_id or uuid.uuid4(),
        session_id=session_id or uuid.uuid4(),
        queue_size=hub_settings.connection_queue_size,
    )
    return connection, socket


async def test_queue_sheds_oldest(settings) -> None:
    """AC-1: a full queue drops the OLDEST frame, never the newest.

    Sound only because frames are full snapshots — the newest strictly supersedes the older.
    Dropping the newest would leave a client holding stale data, which is the opposite of what
    backpressure handling is for (docs/05 §4.4).
    """
    socket = FakeSocket()
    connection = Connection(
        socket, participant_id=uuid.uuid4(), session_id=uuid.uuid4(), queue_size=5
    )
    # No writer task started, so nothing drains: the queue fills exactly as it would behind a
    # stalled socket.
    for i in range(20):
        connection.send({"type": "leaderboard", "version": i})

    drained = []
    while not connection._queue.empty():  # noqa: SLF001 — asserting on internal state is the point
        drained.append(orjson.loads(connection._queue.get_nowait()))  # noqa: SLF001

    assert len(drained) == 5
    # The five most RECENT survived; the first fifteen were shed.
    assert [f["version"] for f in drained] == [15, 16, 17, 18, 19]


async def test_slow_consumer_isolated(settings) -> None:
    """AC-2: one slow socket must not stall the publisher or any other socket."""
    session_id = uuid.uuid4()
    slow, slow_socket = _connection(settings, delay=0.2, session_id=session_id)
    fast, fast_socket = _connection(settings, delay=0.0, session_id=session_id)

    hub = Hub(settings)
    hub.register(slow)
    hub.register(fast)
    try:
        # A broadcast to a stalled consumer must return immediately: `send` enqueues, it never
        # awaits the socket.
        started = asyncio.get_running_loop().time()
        for i in range(10):
            hub.broadcast(session_id, {"type": "leaderboard", "version": i})
        elapsed = asyncio.get_running_loop().time() - started
        assert elapsed < 0.05, "broadcast blocked on a slow consumer"

        await asyncio.sleep(0.3)
        # The fast socket got everything while the slow one was still on its first frames.
        assert len(fast_socket.sent) == 10
        assert len(slow_socket.sent) < 10
    finally:
        await hub.unregister(slow)
        await hub.unregister(fast)


async def test_room_removed_when_empty(settings) -> None:
    """AC-4: the room dict must not grow across a day of sessions."""
    hub = Hub(settings)
    session_id = uuid.uuid4()
    first, _ = _connection(settings, session_id=session_id)
    second, _ = _connection(settings, session_id=session_id)

    hub.register(first)
    hub.register(second)
    assert hub.room_size(session_id) == 2

    await hub.unregister(first)
    assert hub.room_size(session_id) == 1
    assert session_id in hub.sessions()

    await hub.unregister(second)
    assert hub.room_size(session_id) == 0
    assert session_id not in hub.sessions()


async def test_idle_ping(settings) -> None:
    """AC-3: an idle socket receives a periodic keep-alive."""
    get_settings.cache_clear()
    settings.ws_ping_interval_seconds = 0.05
    hub = Hub(settings)
    session_id = uuid.uuid4()
    connection, socket = _connection(settings, session_id=session_id)
    hub.register(connection)
    await hub.start()
    try:
        await asyncio.sleep(0.25)
        pings = [f for f in socket.sent if f.get("type") == "ping"]
        assert pings, "no keep-alive was sent to an idle socket"
        assert "server_time" in pings[0]
    finally:
        await hub.stop()


async def test_broadcast_excludes_nobody_by_default(settings) -> None:
    hub = Hub(settings)
    session_id = uuid.uuid4()
    connections = []
    sockets = []
    for _ in range(3):
        connection, socket = _connection(settings, session_id=session_id)
        hub.register(connection)
        connections.append(connection)
        sockets.append(socket)
    try:
        hub.broadcast(session_id, {"type": "participant_joined"})
        await asyncio.sleep(0.05)
        assert all(len(s.sent) == 1 for s in sockets)
    finally:
        for connection in connections:
            await hub.unregister(connection)


async def test_coalescing_collapses_many_dirty_marks(settings) -> None:
    """ADR-006: N score changes inside one flush window produce ONE broadcast.

    This is the scalability lever — it is what makes frame volume a function of wall-clock time
    rather than of how fast the crowd is answering (docs/05 §4.2).
    """
    settings.leaderboard_flush_ms = 80
    hub = Hub(settings)
    session_id = uuid.uuid4()
    participant_id = uuid.uuid4()

    renders = 0

    async def renderer(sid, needing_ranks):
        nonlocal renders
        renders += 1
        return LeaderboardRender(
            version=renders,
            participant_count=1,
            entries=[
                LeaderboardEntry(
                    rank=1,
                    participant_id=participant_id,
                    display_name="Alex",
                    score=100,
                    correct_count=1,
                )
            ],
        )

    hub.set_renderer(renderer)
    connection, socket = _connection(settings, session_id=session_id, participant_id=participant_id)
    hub.register(connection)
    await hub.start()
    try:
        # 50 score changes in a burst — what a 50-person session answering at once looks like.
        for _ in range(50):
            hub.mark_dirty(session_id)
        await asyncio.sleep(0.2)

        boards = [f for f in socket.sent if f.get("type") == "leaderboard"]
        # Bounded by ticks elapsed (~2), never by the 50 marks.
        assert 1 <= len(boards) <= 3, f"coalescing failed: {len(boards)} frames for 50 marks"
        assert renders <= 3
    finally:
        await hub.stop()


async def test_own_rank_attached_only_outside_top_n(settings) -> None:
    """docs/05 §4.3: entries are rendered once; only `own` differs per recipient."""
    settings.leaderboard_flush_ms = 50
    hub = Hub(settings)
    session_id = uuid.uuid4()
    top_id, tail_id = uuid.uuid4(), uuid.uuid4()

    async def renderer(sid, needing_ranks):
        return LeaderboardRender(
            version=1,
            participant_count=2,
            entries=[
                LeaderboardEntry(
                    rank=1,
                    participant_id=top_id,
                    display_name="Top",
                    score=500,
                    correct_count=5,
                )
            ],
            own={
                tail_id: LeaderboardEntry(
                    rank=47,
                    participant_id=tail_id,
                    display_name="Tail",
                    score=10,
                    correct_count=1,
                )
            },
        )

    hub.set_renderer(renderer)
    top_conn, top_socket = _connection(settings, session_id=session_id, participant_id=top_id)
    tail_conn, tail_socket = _connection(settings, session_id=session_id, participant_id=tail_id)
    hub.register(top_conn)
    hub.register(tail_conn)
    await hub.start()
    try:
        hub.mark_dirty(session_id)
        await asyncio.sleep(0.2)

        top_board = next(f for f in top_socket.sent if f["type"] == "leaderboard")
        tail_board = next(f for f in tail_socket.sent if f["type"] == "leaderboard")

        assert top_board["own"] is None  # already in the entries; `own` would be redundant
        assert tail_board["own"] is not None
        assert tail_board["own"]["rank"] == 47
        # Same rendered entries for both — one sort, N cheap attachments.
        assert top_board["entries"] == tail_board["entries"]
    finally:
        await hub.stop()


async def test_mark_dirty_ignores_sessions_with_no_sockets(settings) -> None:
    """A session nobody is watching must not schedule work."""
    hub = Hub(settings)
    hub.mark_dirty(uuid.uuid4())
    assert hub._dirty == {}  # noqa: SLF001
