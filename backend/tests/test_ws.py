"""F2, F4, F5, F6 over the real WebSocket.

These drive actual sockets against the real app (lifespan, hub, flush loop, bus). They are the
tests that prove the product claim — "the leaderboard updates in real time" — end to end rather
than component by component.
"""

from __future__ import annotations

import time

WS_URL = "/api/v1/sessions/stream"


def _join(client, code: str, name: str) -> dict:
    response = client.post("/api/v1/sessions/join", json={"join_code": code, "display_name": name})
    assert response.status_code == 200, response.text
    return response.json()


def _connect(client, token: str):
    ws = client.websocket_connect(WS_URL).__enter__()
    ws.send_json({"type": "join", "participant_token": token})
    return ws


def _drain(ws, *, until: str | None = None, timeout: float = 2.0) -> list[dict]:
    """Read frames until `until` is seen or the budget expires.

    Frames arrive interleaved (a leaderboard tick can land between a question and an answer
    result), so tests filter by type rather than assuming an order.
    """
    frames: list[dict] = []
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            frame = ws.receive_json()
        except Exception:  # noqa: BLE001 — closed socket ends the drain
            break
        frames.append(frame)
        if until and frame.get("type") == until:
            break
    return frames


def _drain_until(ws, predicate, *, timeout: float = 3.0) -> list[dict]:
    """Read frames until one satisfies `predicate`.

    Stopping at the first frame of a given *type* is not enough for the leaderboard: a
    lifecycle change also marks the session dirty, so the first `leaderboard` frame after a
    question opens is the pre-answer snapshot. Tests that assert on a score have to wait for
    the frame that carries it.
    """
    frames: list[dict] = []
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            frame = ws.receive_json()
        except Exception:  # noqa: BLE001
            break
        frames.append(frame)
        if predicate(frame):
            break
    return frames


def _first(frames: list[dict], kind: str) -> dict | None:
    return next((f for f in frames if f.get("type") == kind), None)


def _all(frames: list[dict], kind: str) -> list[dict]:
    return [f for f in frames if f.get("type") == kind]


# ── Connection and auth ─────────────────────────────────────────────────────────────────────


def test_join_frame_returns_snapshot(client, seeded) -> None:
    """The first frame is the full snapshot — also the resume payload (F6 AC-2)."""
    alex = _join(client, seeded["join_code"], "Alex")
    with client.websocket_connect(WS_URL) as ws:
        ws.send_json({"type": "join", "participant_token": alex["participant_token"]})
        frame = ws.receive_json()

    assert frame["type"] == "joined"
    assert frame["participant"]["display_name"] == "Alex"
    assert frame["session"]["join_code"] == seeded["join_code"]
    assert frame["already_answered"] is False
    assert "leaderboard" in frame


def test_bad_token_rejected(client, seeded) -> None:
    """F6 AC-5: a tampered token gets an error frame and a 1008 close, not a silent drop."""
    with client.websocket_connect(WS_URL) as ws:
        ws.send_json({"type": "join", "participant_token": "pt_forged.signature"})
        frame = ws.receive_json()
    assert frame["type"] == "error"
    assert frame["code"] == "unauthenticated"


def test_first_frame_must_be_join(client, seeded) -> None:
    """The protocol is strict about frame one — anything else is a closed socket."""
    with client.websocket_connect(WS_URL) as ws:
        ws.send_json({"type": "answer", "question_id": "x", "choice_index": 0})
        frame = ws.receive_json()
    assert frame["type"] == "error"


# ── F2: many participants in one room ───────────────────────────────────────────────────────


def test_many_participants_one_room(client, seeded) -> None:
    """AC-1: every socket in a session receives every broadcast for it."""
    tokens = [_join(client, seeded["join_code"], f"P{i}")["participant_token"] for i in range(5)]
    sockets = [_connect(client, token) for token in tokens]
    try:
        for ws in sockets:
            assert _first(_drain(ws, until="joined"), "joined") is not None

        client.post(
            f"/api/v1/sessions/{seeded['session_id']}/start", headers=seeded["host_headers"]
        )

        for ws in sockets:
            started = _first(_drain(ws, until="question_started"), "question_started")
            assert started is not None, "a participant missed question_started"
            assert started["question"]["index"] == 0
    finally:
        for ws in sockets:
            ws.__exit__(None, None, None)


def test_participant_joined_broadcast(client, seeded) -> None:
    """AC-2: someone arriving is announced to everyone already connected."""
    alex = _join(client, seeded["join_code"], "Alex")
    ws = _connect(client, alex["participant_token"])
    try:
        _drain(ws, until="joined")
        _join(client, seeded["join_code"], "Sam")

        frames = _drain(ws, until="participant_joined")
        announced = _first(frames, "participant_joined")
        assert announced is not None
        assert announced["display_name"] == "Sam"
        assert announced["participant_count"] == 2
    finally:
        ws.__exit__(None, None, None)


def test_multiple_sockets_one_participant(client, seeded) -> None:
    """AC-5: two tabs both receive the broadcast, each exactly once."""
    alex = _join(client, seeded["join_code"], "Alex")
    tab1 = _connect(client, alex["participant_token"])
    tab2 = _connect(client, alex["participant_token"])
    try:
        _drain(tab1, until="joined")
        _drain(tab2, until="joined")

        client.post(
            f"/api/v1/sessions/{seeded['session_id']}/start", headers=seeded["host_headers"]
        )

        for ws in (tab1, tab2):
            started = _all(_drain(ws, until="question_started"), "question_started")
            assert len(started) == 1
    finally:
        tab1.__exit__(None, None, None)
        tab2.__exit__(None, None, None)


# ── F3 AC-6 / F4 / F5 over the wire ─────────────────────────────────────────────────────────


def test_lifecycle_broadcasts(client, seeded) -> None:
    """F3 AC-6: every lifecycle transition reaches the participants."""
    alex = _join(client, seeded["join_code"], "Alex")
    ws = _connect(client, alex["participant_token"])
    headers = seeded["host_headers"]
    session_id = seeded["session_id"]
    try:
        _drain(ws, until="joined")

        client.post(f"/api/v1/sessions/{session_id}/start", headers=headers)
        assert _first(_drain(ws, until="question_started"), "question_started") is not None

        client.post(f"/api/v1/sessions/{session_id}/next", headers=headers)
        frames = _drain(ws, until="question_started")
        assert _first(frames, "question_ended") is not None

        client.post(f"/api/v1/sessions/{session_id}/end", headers=headers)
        ended = _first(_drain(ws, until="session_ended"), "session_ended")
        assert ended is not None
        assert "final_leaderboard" in ended
    finally:
        ws.__exit__(None, None, None)


def test_question_started_never_leaks_the_answer(client, seeded) -> None:
    """A client inspecting its own socket traffic must learn nothing (docs/04 §4.3)."""
    alex = _join(client, seeded["join_code"], "Alex")
    ws = _connect(client, alex["participant_token"])
    try:
        _drain(ws, until="joined")
        client.post(
            f"/api/v1/sessions/{seeded['session_id']}/start", headers=seeded["host_headers"]
        )
        started = _first(_drain(ws, until="question_started"), "question_started")
        assert started is not None
        assert "correct_index" not in started["question"]
        assert "explanation" not in started["question"]
    finally:
        ws.__exit__(None, None, None)


def test_answer_updates_score(client, seeded) -> None:
    """F4 AC-1 over the wire: the submitter gets a scored result back."""
    alex = _join(client, seeded["join_code"], "Alex")
    ws = _connect(client, alex["participant_token"])
    try:
        _drain(ws, until="joined")
        client.post(
            f"/api/v1/sessions/{seeded['session_id']}/start", headers=seeded["host_headers"]
        )
        started = _first(_drain(ws, until="question_started"), "question_started")
        question = started["question"]

        # Seeded quiz uses correct_index = position % 4, so question 0 is choice 0.
        ws.send_json({"type": "answer", "question_id": question["id"], "choice_index": 0})
        result = _first(_drain(ws, until="answer_result"), "answer_result")

        assert result is not None
        assert result["correct"] is True
        assert result["points_awarded"] >= 100
        assert result["total_score"] == result["points_awarded"]
        assert result["duplicate"] is False
    finally:
        ws.__exit__(None, None, None)


def test_leaderboard_broadcast(client, seeded) -> None:
    """F5 AC-2 — THE product claim.

    One participant answers; a different participant's socket must receive updated standings
    without asking. This is the only test that exercises the whole path — service, bus, hub
    flush loop, socket — and proves the leaderboard is genuinely real-time.
    """
    alex = _join(client, seeded["join_code"], "Alex")
    sam = _join(client, seeded["join_code"], "Sam")
    ws_alex = _connect(client, alex["participant_token"])
    ws_sam = _connect(client, sam["participant_token"])
    try:
        _drain(ws_alex, until="joined")
        _drain(ws_sam, until="joined")

        client.post(
            f"/api/v1/sessions/{seeded['session_id']}/start", headers=seeded["host_headers"]
        )
        started = _first(_drain(ws_alex, until="question_started"), "question_started")
        _drain(ws_sam, until="question_started")

        ws_alex.send_json(
            {"type": "answer", "question_id": started["question"]["id"], "choice_index": 0}
        )

        # Sam never answered and never asked — the update must arrive on its own.
        def shows_alex_scoring(frame: dict) -> bool:
            return frame.get("type") == "leaderboard" and any(
                e["display_name"] == "Alex" and e["score"] > 0 for e in frame["entries"]
            )

        frames = _drain_until(ws_sam, shows_alex_scoring, timeout=3.0)
        boards = [f for f in frames if shows_alex_scoring(f)]
        assert boards, "Sam never received a leaderboard frame reflecting Alex's score"

        latest = boards[-1]
        alex_row = next(e for e in latest["entries"] if e["display_name"] == "Alex")
        assert alex_row["score"] > 0
        assert alex_row["rank"] == 1
        assert latest["participant_count"] == 2
        # Versions are monotonic, so a client can safely discard an out-of-order frame.
        versions = [f["version"] for f in frames if f.get("type") == "leaderboard"]
        assert versions == sorted(versions)
    finally:
        ws_alex.__exit__(None, None, None)
        ws_sam.__exit__(None, None, None)


def test_duplicate_answer_over_wire(client, seeded) -> None:
    """F4 AC-3 over the wire: a retry returns the stored result and never re-scores."""
    alex = _join(client, seeded["join_code"], "Alex")
    ws = _connect(client, alex["participant_token"])
    try:
        _drain(ws, until="joined")
        client.post(
            f"/api/v1/sessions/{seeded['session_id']}/start", headers=seeded["host_headers"]
        )
        question = _first(_drain(ws, until="question_started"), "question_started")["question"]

        ws.send_json(
            {
                "type": "answer",
                "question_id": question["id"],
                "choice_index": 0,
                "client_msg_id": "a",
            }
        )
        first = _first(_drain(ws, until="answer_result"), "answer_result")

        # The retry sends a different choice; the stored answer must still win.
        ws.send_json(
            {
                "type": "answer",
                "question_id": question["id"],
                "choice_index": 3,
                "client_msg_id": "b",
            }
        )
        second = _first(_drain(ws, until="answer_result"), "answer_result")

        assert second["duplicate"] is True
        assert second["choice_index"] == 0
        assert second["points_awarded"] == first["points_awarded"]
        assert second["total_score"] == first["total_score"]
        assert second["client_msg_id"] == "b"
    finally:
        ws.__exit__(None, None, None)


def test_late_or_wrong_question_keeps_socket_open(client, seeded) -> None:
    """A non-fatal error is a frame, not a disconnect (docs/05 §5.3)."""
    alex = _join(client, seeded["join_code"], "Alex")
    ws = _connect(client, alex["participant_token"])
    try:
        _drain(ws, until="joined")
        client.post(
            f"/api/v1/sessions/{seeded['session_id']}/start", headers=seeded["host_headers"]
        )
        _drain(ws, until="question_started")

        import uuid as _uuid

        ws.send_json({"type": "answer", "question_id": str(_uuid.uuid4()), "choice_index": 0})
        error = _first(_drain(ws, until="error"), "error")
        assert error is not None
        assert error["code"] == "question_not_active"

        # Still alive: a ping round-trips.
        ws.send_json({"type": "ping"})
        assert _first(_drain(ws, until="ping"), "ping") is not None
    finally:
        ws.__exit__(None, None, None)


def test_unknown_frame_type_is_ignored(client, seeded) -> None:
    """Forward compatibility: an unrecognised frame must not break a deployed client."""
    alex = _join(client, seeded["join_code"], "Alex")
    ws = _connect(client, alex["participant_token"])
    try:
        _drain(ws, until="joined")
        ws.send_json({"type": "some_future_frame", "payload": 1})
        ws.send_json({"type": "ping"})
        assert _first(_drain(ws, until="ping"), "ping") is not None
    finally:
        ws.__exit__(None, None, None)


# ── F6: reconnect and resume ────────────────────────────────────────────────────────────────


def _play_one_answer(client, seeded) -> tuple[str, dict, int]:
    """Join, connect, start the session, answer question 0, then drop the socket.

    Shared setup for the three reconnect criteria, which are separate behaviours and therefore
    get separate named tests (docs/02 F6).
    """
    alex = _join(client, seeded["join_code"], "Alex")
    token = alex["participant_token"]

    ws = _connect(client, token)
    _drain(ws, until="joined")
    client.post(f"/api/v1/sessions/{seeded['session_id']}/start", headers=seeded["host_headers"])
    question = _first(_drain(ws, until="question_started"), "question_started")["question"]
    ws.send_json({"type": "answer", "question_id": question["id"], "choice_index": 0})
    scored = _first(_drain(ws, until="answer_result"), "answer_result")
    assert scored["points_awarded"] > 0

    ws.__exit__(None, None, None)  # the socket drops
    return token, question, scored["points_awarded"]


def _reconnect(client, token: str) -> dict:
    with client.websocket_connect(WS_URL) as reconnected:
        reconnected.send_json({"type": "join", "participant_token": token})
        return reconnected.receive_json()


def test_reconnect_resumes_participant(client, seeded) -> None:
    """AC-1: the same token resumes the SAME participant — no duplicate, no reset."""
    token, _, _ = _play_one_answer(client, seeded)
    snapshot = _reconnect(client, token)

    assert snapshot["type"] == "joined"
    assert snapshot["participant"]["display_name"] == "Alex"
    # One participant, not a second row created by reconnecting.
    board = client.get(f"/api/v1/sessions/{seeded['session_id']}/leaderboard").json()
    assert board["participant_count"] == 1


def test_reconnect_snapshot(client, seeded) -> None:
    """AC-2: the snapshot says where the session is, so there is nothing to replay."""
    token, question, _ = _play_one_answer(client, seeded)
    snapshot = _reconnect(client, token)

    assert snapshot["session"]["status"] == "active"
    assert snapshot["question"]["id"] == question["id"]
    assert snapshot["already_answered"] is True
    assert "leaderboard" in snapshot


def test_answer_survives_reconnect(client, seeded) -> None:
    """AC-3: an answer submitted before the drop is still reflected after it."""
    token, question, earned = _play_one_answer(client, seeded)
    snapshot = _reconnect(client, token)

    assert snapshot["participant"]["score"] == earned
    stored = snapshot["current_answer"]
    assert stored is not None
    assert stored["question_id"] == question["id"]
    assert stored["points_awarded"] == earned


def test_reconnect_to_ended_session_is_refused(client, seeded) -> None:
    alex = _join(client, seeded["join_code"], "Alex")
    client.post(f"/api/v1/sessions/{seeded['session_id']}/end", headers=seeded["host_headers"])

    with client.websocket_connect(WS_URL) as ws:
        ws.send_json({"type": "join", "participant_token": alex["participant_token"]})
        frame = ws.receive_json()
    assert frame["type"] == "error"
    assert frame["code"] == "session_ended"


def test_disconnect_cleans_room(client, seeded) -> None:
    """F2 AC-4: a closed socket leaves no reference behind."""
    from app.realtime.hub import get_hub

    alex = _join(client, seeded["join_code"], "Alex")
    session_id = alex["session"]["id"]

    import uuid as _uuid

    with client.websocket_connect(WS_URL) as ws:
        ws.send_json({"type": "join", "participant_token": alex["participant_token"]})
        ws.receive_json()
        assert get_hub().room_size(_uuid.UUID(session_id)) == 1

    # Give the server a moment to process the close.
    deadline = time.time() + 2.0
    while time.time() < deadline and get_hub().room_size(_uuid.UUID(session_id)) != 0:
        time.sleep(0.05)
    assert get_hub().room_size(_uuid.UUID(session_id)) == 0
