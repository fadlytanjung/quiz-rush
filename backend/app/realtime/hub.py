"""The connection hub: rooms, backpressure, and coalesced broadcasting.

Three objects, each with exactly one job (docs/05 §1):

  Connection  one socket   — a bounded outbound queue and a writer task. Owns backpressure.
  Room        one session  — the set of connections on THIS instance for that session.
  Hub         one process  — routes events to rooms, and owns the coalescing flush loop.

The hub is deliberately local: it knows only the sockets this process holds. Cross-instance
delivery is the bus's job, and the hub simply subscribes to it. Keeping those two concerns
apart is what lets an instance be stateless with respect to session state.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import time
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

import orjson

from app.core import metrics
from app.core.config import Settings
from app.realtime import protocol
from app.schemas.quiz import LeaderboardEntry, LeaderboardFrame
from app.schemas.realtime import BusEventType

log = logging.getLogger(__name__)


@dataclass
class LeaderboardRender:
    """One session's standings, rendered once per tick.

    `own` carries the rows for participants outside the top N who are connected to *this*
    instance — fetched in a single pipelined call rather than one per socket (docs/05 §4.3).
    """

    version: int
    participant_count: int
    entries: list[LeaderboardEntry]
    own: dict[uuid.UUID, LeaderboardEntry] = field(default_factory=dict)


LeaderboardRenderer = Callable[[uuid.UUID, list[uuid.UUID]], Awaitable[LeaderboardRender]]


class Connection:
    """One WebSocket, with a bounded outbound queue and a dedicated writer task."""

    def __init__(
        self,
        websocket: Any,
        *,
        participant_id: uuid.UUID | None,
        session_id: uuid.UUID,
        queue_size: int,
        is_host: bool = False,
    ) -> None:
        self.websocket = websocket
        # None for a host: a host watches the session but never plays it, so there is no
        # participant row and no score (docs/11 §2).
        self.participant_id = participant_id
        self.session_id = session_id
        # Hosts receive the same frames plus, where one exists, a host-only variant carrying the
        # answer key — which must never reach a player.
        self.is_host = is_host
        self.id = uuid.uuid4()
        self._queue: asyncio.Queue[bytes] = asyncio.Queue(maxsize=queue_size)
        self._writer: asyncio.Task[None] | None = None
        self._closed = False

    def start(self) -> None:
        self._writer = asyncio.create_task(self._run_writer(), name=f"ws-writer-{self.id}")

    def send(self, frame: dict[str, Any]) -> None:
        """Enqueue a frame. Never blocks, never raises, never waits on the socket.

        Full queue → drop the OLDEST frame (F7 AC-1). This is sound only because every frame is
        a full snapshot: the newest strictly supersedes the older one, so shedding the oldest
        loses nothing, while shedding the newest would leave the client holding stale data. It
        is precisely why the contract specifies snapshots and not deltas (docs/04 §4.6).

        Not awaiting the socket here is what isolates a slow consumer: one participant on a bad
        connection cannot stall the publisher or any other participant (F7 AC-2).
        """
        if self._closed:
            metrics.frames_dropped.labels("closed").inc()
            return

        payload = orjson.dumps(frame)
        if self._queue.full():
            with contextlib.suppress(asyncio.QueueEmpty):
                self._queue.get_nowait()
            metrics.frames_dropped.labels("queue_full").inc()
        with contextlib.suppress(asyncio.QueueFull):
            self._queue.put_nowait(payload)
            metrics.frames_sent.labels(frame.get("type", "unknown")).inc()

    async def _run_writer(self) -> None:
        try:
            while not self._closed:
                payload = await self._queue.get()
                metrics.send_queue_depth.observe(self._queue.qsize())
                await self.websocket.send_text(payload.decode())
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001 — a dead socket is ordinary, not exceptional
            log.debug("connection writer stopped", exc_info=True)
        finally:
            self._closed = True

    async def close(self) -> None:
        self._closed = True
        if self._writer is not None:
            self._writer.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await self._writer


class Hub:
    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._rooms: dict[uuid.UUID, set[Connection]] = {}
        # Sessions whose standings changed since the last flush, with the timestamp of the
        # change that dirtied them — that timestamp is what `quiz_broadcast_lag_seconds`
        # measures against (docs/06 §2.2).
        self._dirty: dict[uuid.UUID, float] = {}
        self._renderer: LeaderboardRenderer | None = None
        self._flush_task: asyncio.Task[None] | None = None
        self._ping_task: asyncio.Task[None] | None = None
        self._running = False

    # ── lifecycle ───────────────────────────────────────────────────────────────────────────

    def set_renderer(self, renderer: LeaderboardRenderer) -> None:
        """Injected at startup so `realtime` never imports `services` — the layering rule
        (docs/01 §3.3) points one way, and this is the seam that keeps it that way."""
        self._renderer = renderer

    async def start(self) -> None:
        if self._running:
            return
        self._running = True
        self._flush_task = asyncio.create_task(self._flush_loop(), name="hub-flush")
        self._ping_task = asyncio.create_task(self._ping_loop(), name="hub-ping")

    async def stop(self) -> None:
        self._running = False
        for task in (self._flush_task, self._ping_task):
            if task is not None:
                task.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await task
        for room in list(self._rooms.values()):
            for connection in list(room):
                await connection.close()
        self._rooms.clear()
        self._dirty.clear()

    # ── rooms ───────────────────────────────────────────────────────────────────────────────

    def register(self, connection: Connection) -> None:
        self._rooms.setdefault(connection.session_id, set()).add(connection)
        connection.start()
        metrics.connections_open.inc()
        metrics.active_sessions.set(len(self._rooms))

    async def unregister(self, connection: Connection) -> None:
        room = self._rooms.get(connection.session_id)
        if room is not None:
            room.discard(connection)
            # Drop the empty room, or `_rooms` grows without bound across a day of sessions
            # (F7 AC-4).
            if not room:
                self._rooms.pop(connection.session_id, None)
                self._dirty.pop(connection.session_id, None)
        await connection.close()
        metrics.connections_open.dec()
        metrics.active_sessions.set(len(self._rooms))

    def room_size(self, session_id: uuid.UUID) -> int:
        """Connections in a room, hosts included."""
        return len(self._rooms.get(session_id, ()))

    def player_count(self, session_id: uuid.UUID) -> int:
        """Distinct *players* connected here — hosts excluded, multiple tabs counted once.

        A host is watching, not playing, and one participant with two tabs is still one player.
        Counting raw connections would report both as extra people.
        """
        return len(
            {
                connection.participant_id
                for connection in self._rooms.get(session_id, ())
                if not connection.is_host and connection.participant_id is not None
            }
        )

    def connection_count(self) -> int:
        return sum(len(room) for room in self._rooms.values())

    def sessions(self) -> list[uuid.UUID]:
        return list(self._rooms.keys())

    # ── delivery ────────────────────────────────────────────────────────────────────────────

    def broadcast(
        self,
        session_id: uuid.UUID,
        frame: dict[str, Any],
        *,
        exclude: uuid.UUID | None = None,
        host_frame: dict[str, Any] | None = None,
    ) -> None:
        """Send one frame to every local socket in a session. Immediate, not coalesced.

        `host_frame`, when given, replaces `frame` for host connections only. That is how the
        host screen gets the answer key while the same event leaves players' frames untouched —
        one bus event, two audiences, and no chance of the key leaking by forgetting to strip it
        (docs/11 §3).
        """
        room = self._rooms.get(session_id)
        if not room:
            return
        sent = 0
        for connection in tuple(room):
            if exclude is not None and connection.id == exclude:
                continue
            connection.send(host_frame if (connection.is_host and host_frame) else frame)
            sent += 1
        if sent:
            metrics.broadcast_fanout.observe(sent)

    def send_to_participant(
        self, session_id: uuid.UUID, participant_id: uuid.UUID, frame: dict[str, Any]
    ) -> None:
        """All of a participant's sockets — two tabs both get it, each exactly once (F2 AC-5)."""
        for connection in tuple(self._rooms.get(session_id, ())):
            if connection.participant_id == participant_id:
                connection.send(frame)

    def mark_dirty(self, session_id: uuid.UUID) -> None:
        """Flag a session for a leaderboard broadcast on the next tick.

        THE scalability lever (ADR-006). Twenty answers inside one 150 ms window mark the
        session dirty twenty times and produce ONE broadcast — so frame volume is bounded by
        wall-clock time rather than by how fast the crowd is answering.
        """
        if session_id in self._rooms:
            self._dirty.setdefault(session_id, time.perf_counter())

    # ── loops ───────────────────────────────────────────────────────────────────────────────

    async def _flush_loop(self) -> None:
        interval = self._settings.leaderboard_flush_ms / 1000.0
        while self._running:
            try:
                await asyncio.sleep(interval)
                if not self._dirty:
                    continue
                pending, self._dirty = self._dirty, {}
                for session_id, dirtied_at in pending.items():
                    await self._flush_session(session_id, dirtied_at)
            except asyncio.CancelledError:
                raise
            except Exception:  # noqa: BLE001 — the loop must outlive one bad session
                log.warning("leaderboard flush failed", exc_info=True)

    async def _flush_session(self, session_id: uuid.UUID, dirtied_at: float) -> None:
        room = self._rooms.get(session_id)
        if not room or self._renderer is None:
            return

        connected = [connection.participant_id for connection in room]
        render = await self._renderer(session_id, connected)

        top_ids = {entry.participant_id for entry in render.entries}
        base = LeaderboardFrame(
            version=render.version,
            participant_count=render.participant_count,
            entries=render.entries,
        )
        # Rendered ONCE per session per tick. Only `own` differs per recipient, and it is
        # attached from the already-computed map — one sort, N cheap attachments.
        base_frame = protocol.leaderboard(base)

        for connection in tuple(room):
            if connection.participant_id in top_ids:
                connection.send(base_frame)
            else:
                own = render.own.get(connection.participant_id)
                connection.send({**base_frame, "own": own.model_dump(mode="json") if own else None})

        metrics.broadcast_lag.observe(time.perf_counter() - dirtied_at)
        metrics.broadcast_fanout.observe(len(room))

    async def _ping_loop(self) -> None:
        """Server-initiated keep-alive (F7 AC-3).

        Intermediary proxies reap idle connections — Cloud Run's is 15 minutes, but a corporate
        proxy in between may be far more aggressive. A periodic frame keeps them open and gives
        the client a liveness signal of its own.
        """
        while self._running:
            try:
                await asyncio.sleep(self._settings.ws_ping_interval_seconds)
                frame = protocol.ping()
                for session_id in list(self._rooms.keys()):
                    self.broadcast(session_id, frame)
            except asyncio.CancelledError:
                raise
            except Exception:  # noqa: BLE001
                log.warning("ping loop failed", exc_info=True)

    # ── bus subscription ────────────────────────────────────────────────────────────────────

    async def handle_bus_event(self, event: dict[str, Any]) -> None:
        """Deliver a bus event to local sockets.

        Every event arrives here — including ones this instance published itself, which came
        back through the transport (ADR-005). `score_changed` is the only event that does not
        broadcast a frame directly: it marks the session dirty and lets the flush loop coalesce.
        """
        try:
            session_id = uuid.UUID(str(event["session_id"]))
        except (KeyError, ValueError):
            return

        event_type = event.get("type")
        if event_type == BusEventType.SCORE_CHANGED:
            self.mark_dirty(session_id)
            return

        frame = event.get("frame")
        if isinstance(frame, dict):
            self.broadcast(session_id, frame, host_frame=event.get("host_frame"))
            # Anything that changes who is on the board, or what the board is showing, refreshes
            # the standings on the next tick rather than making the client ask.
            #
            # PARTICIPANT_JOINED belongs here and was missing: a new player was announced but the
            # leaderboard was not re-rendered, so everyone already connected saw the participant
            # count rise while the list stayed unchanged — the player only appeared once
            # something else happened to dirty the session (docs/11 §5).
            if event_type in {
                BusEventType.PARTICIPANT_JOINED,
                BusEventType.PARTICIPANT_LEFT,
                BusEventType.QUESTION_STARTED,
                BusEventType.QUESTION_ENDED,
                BusEventType.SESSION_ENDED,
            }:
                self.mark_dirty(session_id)


_hub: Hub | None = None


def get_hub() -> Hub:
    assert _hub is not None, "hub not initialised — call init_hub() first"
    return _hub


def init_hub(settings: Settings) -> Hub:
    global _hub
    if _hub is None:
        _hub = Hub(settings)
    return _hub


async def reset_hub() -> None:
    """Tear the singleton down. Used by the test fixtures between cases."""
    global _hub
    if _hub is not None:
        await _hub.stop()
    _hub = None
