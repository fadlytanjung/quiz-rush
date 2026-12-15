"""The WebSocket endpoint (docs/04 §2–§4).

The frame loop and nothing else: authenticate the first frame, register the socket with the hub,
then translate inbound frames into service calls. All rules live in `SessionService`.

Session handling is deliberately per-operation rather than per-connection. A socket lives for
minutes; holding one `AsyncSession` open for its lifetime would pin a pooled connection while
doing nothing, and 500 idle learners would exhaust the pool without issuing a single query.
"""

from __future__ import annotations

import logging
import time
import uuid

import orjson
from fastapi import APIRouter, WebSocket, WebSocketDisconnect
from pydantic import ValidationError

from app.core import errors, metrics
from app.core.config import get_settings
from app.core.context import set_request_id, set_session_id
from app.core.security import verify_participant_token
from app.db.base import utcnow
from app.db.session import session_scope
from app.providers.redis import get_redis
from app.realtime import protocol
from app.realtime.bus import get_bus
from app.realtime.hub import Connection, get_hub
from app.repositories.leaderboard_repo import build_leaderboard_store
from app.repositories.participant_repo import ParticipantRepo
from app.repositories.session_repo import SessionRepo
from app.schemas.realtime import AnswerFrame, BusEventType
from app.services.session_service import SessionService

log = logging.getLogger(__name__)

router = APIRouter(tags=["stream"])


class RateLimiter:
    """Token bucket, per connection (docs/05 §5.5).

    An answer flood should cost the client, not the database. Refills continuously so a normal
    burst (tapping through several questions quickly) passes while a script does not.
    """

    def __init__(self, rate: float, burst: int) -> None:
        self._rate = rate
        self._burst = burst
        self._tokens = float(burst)
        self._last = time.monotonic()

    def allow(self) -> bool:
        now = time.monotonic()
        self._tokens = min(self._burst, self._tokens + (now - self._last) * self._rate)
        self._last = now
        if self._tokens < 1.0:
            return False
        self._tokens -= 1.0
        return True


@router.websocket("/sessions/stream")
async def session_stream(websocket: WebSocket) -> None:
    await websocket.accept()
    settings = get_settings()
    set_request_id(str(uuid.uuid4()))

    # ── Frame 1 must be `join`, and it carries the credentials ───────────────────────────────
    # Auth rides here rather than in the query string: URLs are written to access logs and proxy
    # logs, and the browser cannot set headers on a WS handshake (docs/04 §2).
    try:
        raw = await websocket.receive_text()
        start = orjson.loads(raw)
    except (WebSocketDisconnect, orjson.JSONDecodeError, TypeError):
        await _close(websocket, "bad_request", "Expected a join frame.")
        return

    # A host watches the same session over the same endpoint, with a different credential and no
    # participant row (docs/11 §2). Routing both through one socket keeps the frame protocol and
    # the room registry single — a host is just a connection that cannot answer.
    if start.get("type") == "join_host":
        await _host_stream(websocket, start, settings)
        return

    if start.get("type") != "join" or not start.get("participant_token"):
        await _close(websocket, "bad_request", "Expected a join frame with participant_token.")
        return

    try:
        claims = verify_participant_token(start["participant_token"], settings)
    except errors.AppError as exc:
        metrics.connections_total.labels("rejected_auth").inc()
        await _close(websocket, exc.code, exc.message)
        return

    set_session_id(str(claims.session_id))

    # ── Load the snapshot ────────────────────────────────────────────────────────────────────
    store = build_leaderboard_store(get_redis(), settings)
    bus = get_bus()
    hub = get_hub()

    try:
        async with session_scope() as db:
            participant = await ParticipantRepo(db).get(claims.participant_id)
            quiz_session = await SessionRepo(db).get(claims.session_id)
            if participant is None or quiz_session is None:
                await _close(websocket, "session_not_found", "That session no longer exists.")
                return
            if quiz_session.is_ended:
                await _close(websocket, "session_ended", "This quiz has finished.")
                return

            service = SessionService(db, settings=settings, store=store, bus=bus)
            (
                session_public,
                question,
                already_answered,
                leaderboard,
                current_answer,
            ) = await service.snapshot_for(participant, quiz_session)
            await ParticipantRepo(db).touch(participant)
            await db.commit()

            snapshot = protocol.joined(
                participant=service.participant_public(participant),
                session=session_public,
                question=question,
                already_answered=already_answered,
                leaderboard=leaderboard,
                current_answer=current_answer,
            )
            display_name = participant.display_name
    except errors.AppError as exc:
        await _close(websocket, exc.code, exc.message)
        return

    connection = Connection(
        websocket,
        participant_id=claims.participant_id,
        session_id=claims.session_id,
        queue_size=settings.connection_queue_size,
    )
    hub.register(connection)
    metrics.connections_total.labels("accepted").inc()
    # Reconnect and first-connect are the same code path, so every connection test exercises
    # resume too (F6 AC-2).
    connection.send(snapshot)
    log.info("stream connected", extra={"participant_id": str(claims.participant_id)})

    limiter = RateLimiter(settings.ws_rate_limit_per_second, settings.ws_rate_limit_burst)

    try:
        while True:
            raw = await websocket.receive_text()
            # Stamped the instant the frame arrives, then threaded through — so the measured
            # latency is the participant's, not our queueing (ADR-002).
            received_at = utcnow()

            if len(raw) > settings.ws_max_frame_bytes:
                connection.send(protocol.error("validation_error", "Frame too large."))
                continue
            if not limiter.allow():
                connection.send(protocol.error("rate_limited", "Too many messages. Slow down."))
                continue

            try:
                message = orjson.loads(raw)
            except orjson.JSONDecodeError:
                connection.send(protocol.error("validation_error", "Malformed frame."))
                continue

            kind = message.get("type")
            if kind == "ping":
                connection.send(protocol.ping())
                continue
            if kind != "answer":
                # Unknown frame types are ignored, not fatal — that is what lets us add frames
                # without breaking deployed clients (docs/04 §4).
                continue

            try:
                frame = AnswerFrame.model_validate(message)
            except ValidationError:
                connection.send(protocol.error("validation_error", "Malformed answer frame."))
                continue

            try:
                async with session_scope() as db:
                    service = SessionService(db, settings=settings, store=store, bus=bus)
                    result = await service.submit_answer(
                        participant_id=claims.participant_id,
                        session_id=claims.session_id,
                        question_id=frame.question_id,
                        choice_index=frame.choice_index,
                        client_msg_id=frame.client_msg_id,
                        received_at=received_at,
                    )
                connection.send(result.frame)
            except errors.AppError as exc:
                # Non-fatal by default: closing a socket over a late answer would be a worse
                # experience than the late answer.
                connection.send(protocol.error(exc.code, exc.message))
                if exc.fatal:
                    break

    except WebSocketDisconnect:
        pass
    except Exception:  # noqa: BLE001 — never leak internals to a client
        log.warning("stream failed", exc_info=True)
    finally:
        await hub.unregister(connection)
        try:
            await bus.publish(
                {
                    "type": BusEventType.PARTICIPANT_LEFT,
                    "session_id": str(claims.session_id),
                    "frame": protocol.participant_left(
                        claims.participant_id, display_name, hub.player_count(claims.session_id)
                    ),
                }
            )
        except Exception:  # noqa: BLE001
            log.debug("participant_left publish failed", exc_info=True)
        log.info("stream disconnected", extra={"participant_id": str(claims.participant_id)})


async def _host_stream(websocket: WebSocket, start: dict, settings) -> None:
    """The host's read-only stream.

    Authenticated by the session's host token or an admin token — the same two credentials that
    authorise the lifecycle endpoints, so there is no third way to become a host.

    A host receives every session frame plus the host-only variants carrying the answer key, and
    has no participant row, no score, and no path to `submit_answer`. Hosting and playing are
    mutually exclusive by construction, not by a UI that hides a button (docs/11 §2).
    """
    from app.core.security import verify_admin_token, verify_host_token

    join_code = str(start.get("join_code") or "").strip()
    if not join_code:
        await _close(websocket, "bad_request", "Expected join_code in the join_host frame.")
        return

    store = build_leaderboard_store(get_redis(), settings)
    bus = get_bus()
    hub = get_hub()

    try:
        async with session_scope() as db:
            service = SessionService(db, settings=settings, store=store, bus=bus)
            quiz_session = await service.session_by_code(join_code)
            if quiz_session is None:
                await _close(websocket, "session_not_found", "No live session with that code.")
                return

            authorised = verify_host_token(
                start.get("host_token"), quiz_session.host_token_hash
            ) or verify_admin_token(start.get("admin_token"), settings)
            if not authorised:
                metrics.connections_total.labels("rejected_auth").inc()
                await _close(websocket, "forbidden", "Host credentials are missing or invalid.")
                return

            set_session_id(str(quiz_session.id))
            (
                session_public,
                question,
                started_at,
                deadline,
                leaderboard,
            ) = await service.host_snapshot(quiz_session)
            snapshot = protocol.host_joined(
                session=session_public,
                question=question,
                started_at=started_at,
                deadline_at=deadline,
                leaderboard=leaderboard,
            )
            session_id = quiz_session.id
    except errors.AppError as exc:
        await _close(websocket, exc.code, exc.message)
        return

    connection = Connection(
        websocket,
        participant_id=None,
        session_id=session_id,
        queue_size=settings.connection_queue_size,
        is_host=True,
    )
    hub.register(connection)
    metrics.connections_total.labels("accepted_host").inc()
    connection.send(snapshot)
    log.info("host stream connected", extra={"session_id": str(session_id)})

    try:
        while True:
            raw = await websocket.receive_text()
            # A host has no game actions. Frames are read only to detect the disconnect and to
            # answer a keep-alive — an `answer` frame from here is ignored, not rejected, because
            # there is no participant it could belong to.
            try:
                message = orjson.loads(raw)
            except orjson.JSONDecodeError:
                continue
            if message.get("type") == "ping":
                connection.send(protocol.ping())
    except WebSocketDisconnect:
        pass
    except Exception:  # noqa: BLE001
        log.warning("host stream failed", exc_info=True)
    finally:
        await hub.unregister(connection)
        log.info("host stream disconnected", extra={"session_id": str(session_id)})


async def _close(websocket: WebSocket, code: str, message: str) -> None:
    """Report the reason, then close with 1008.

    Sending the frame before closing is what lets a client show "your session expired" instead
    of a bare close code the user cannot act on.
    """
    try:
        await websocket.send_text(orjson.dumps(protocol.error(code, message)).decode())
        await websocket.close(code=1008)
    except Exception:  # noqa: BLE001
        pass
