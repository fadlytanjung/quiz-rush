"""F13 — the host stream, and the regressions that motivated it (docs/11).

Each test here exists because of a specific reported failure, not because a feature needed
coverage. The names say which.
"""

from __future__ import annotations

import time

WS_URL = "/api/v1/sessions/stream"


def _join(client, code: str, name: str) -> dict:
    response = client.post("/api/v1/sessions/join", json={"join_code": code, "display_name": name})
    assert response.status_code == 200, response.text
    return response.json()


def _drain(ws, predicate, *, timeout: float = 3.0) -> list[dict]:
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


def _host_socket(client, code: str, host_token: str):
    ws = client.websocket_connect(WS_URL).__enter__()
    ws.send_json({"type": "join_host", "join_code": code, "host_token": host_token})
    return ws


# ── The reported regression: a new player never appeared for people already connected ───────


def test_new_player_appears_on_an_existing_player_leaderboard(client, seeded) -> None:
    """REGRESSION: `participant_joined` was broadcast but never marked the session dirty.

    Everyone already connected saw the participant COUNT rise while the leaderboard list stayed
    unchanged — the new player only appeared once something else happened to dirty the session.
    Reported as "raju doesn't show up until the host clicks something".
    """
    first = _join(client, seeded["join_code"], "sarah")

    ws = client.websocket_connect(WS_URL).__enter__()
    try:
        ws.send_json({"type": "join", "participant_token": first["participant_token"]})
        _drain(ws, lambda f: f.get("type") == "joined")

        # A second player joins. Nothing else happens — no start, no answer, no click.
        _join(client, seeded["join_code"], "raju")

        def shows_raju(frame: dict) -> bool:
            return frame.get("type") == "leaderboard" and any(
                e["display_name"] == "raju" for e in frame["entries"]
            )

        frames = _drain(ws, shows_raju)
        assert any(shows_raju(f) for f in frames), (
            "an already-connected player never saw the new joiner on the leaderboard"
        )
    finally:
        ws.__exit__(None, None, None)


def test_lobby_orders_players_by_arrival(client, seeded) -> None:
    """Unscored players all tied, so Redis ordered them arbitrarily by member id."""
    for name in ("first", "second", "third"):
        _join(client, seeded["join_code"], name)
        time.sleep(0.15)  # deciseconds are the tie-break resolution

    board = client.get(f"/api/v1/sessions/{seeded['session_id']}/leaderboard").json()
    assert [e["display_name"] for e in board["entries"]] == ["first", "second", "third"]


# ── The reported regression: a reload looked like it lost the answer ────────────────────────


def test_answer_survives_a_reload(client, seeded) -> None:
    """REGRESSION: `joined` said `already_answered` but not WHAT was answered.

    After a refresh the choices were locked with nothing selected and no feedback, which reads
    as "my answer was lost" — even though the row was in the database the whole time.
    """
    alex = _join(client, seeded["join_code"], "Alex")
    token = alex["participant_token"]

    ws = client.websocket_connect(WS_URL).__enter__()
    ws.send_json({"type": "join", "participant_token": token})
    _drain(ws, lambda f: f.get("type") == "joined")

    client.post(f"/api/v1/sessions/{seeded['session_id']}/start", headers=seeded["host_headers"])
    started = _drain(ws, lambda f: f.get("type") == "question_started")
    question = next(f for f in started if f["type"] == "question_started")["question"]

    ws.send_json({"type": "answer", "question_id": question["id"], "choice_index": 0})
    result = next(
        f
        for f in _drain(ws, lambda f: f.get("type") == "answer_result")
        if f["type"] == "answer_result"
    )
    ws.__exit__(None, None, None)  # the tab reloads

    # A reload is just a reconnect with the stored token.
    with client.websocket_connect(WS_URL) as reconnected:
        reconnected.send_json({"type": "join", "participant_token": token})
        snapshot = reconnected.receive_json()

    assert snapshot["already_answered"] is True
    stored = snapshot["current_answer"]
    assert stored is not None, "the stored answer was not returned after reload"
    assert stored["question_id"] == question["id"]
    assert stored["choice_index"] == 0
    assert stored["correct"] == result["correct"]
    assert stored["correct_index"] == result["correct_index"]
    assert stored["points_awarded"] == result["points_awarded"]
    # And the score itself, which always came from the database.
    assert snapshot["participant"]["score"] == result["total_score"]


def test_no_stored_answer_before_answering(client, seeded) -> None:
    alex = _join(client, seeded["join_code"], "Alex")
    client.post(f"/api/v1/sessions/{seeded['session_id']}/start", headers=seeded["host_headers"])

    with client.websocket_connect(WS_URL) as ws:
        ws.send_json({"type": "join", "participant_token": alex["participant_token"]})
        snapshot = ws.receive_json()

    assert snapshot["already_answered"] is False
    assert snapshot["current_answer"] is None


# ── The host stream ─────────────────────────────────────────────────────────────────────────


def test_host_connects_with_the_host_token(client, seeded) -> None:
    ws = _host_socket(client, seeded["join_code"], seeded["host_token"])
    try:
        frame = ws.receive_json()
        assert frame["type"] == "host_joined"
        assert frame["session"]["join_code"] == seeded["join_code"]
        # A host has no participant and no score — they watch, they do not play.
        assert "participant" not in frame
        assert "leaderboard" in frame
    finally:
        ws.__exit__(None, None, None)


def test_host_stream_rejects_a_bad_token(client, seeded) -> None:
    with client.websocket_connect(WS_URL) as ws:
        ws.send_json(
            {"type": "join_host", "join_code": seeded["join_code"], "host_token": "ht_wrong"}
        )
        frame = ws.receive_json()
    assert frame["type"] == "error"
    assert frame["code"] == "forbidden"


def test_host_stream_rejects_a_participant_token(client, seeded) -> None:
    """A player must not be able to promote themselves to host by swapping the frame type."""
    alex = _join(client, seeded["join_code"], "Alex")
    with client.websocket_connect(WS_URL) as ws:
        ws.send_json(
            {
                "type": "join_host",
                "join_code": seeded["join_code"],
                "host_token": alex["participant_token"],
            }
        )
        frame = ws.receive_json()
    assert frame["type"] == "error"
    assert frame["code"] == "forbidden"


def test_host_receives_the_answer_key_and_players_do_not(client, seeded) -> None:
    """The host-only frame variant: one bus event, two audiences (docs/11 §3)."""
    alex = _join(client, seeded["join_code"], "Alex")

    host_ws = _host_socket(client, seeded["join_code"], seeded["host_token"])
    player_ws = client.websocket_connect(WS_URL).__enter__()
    try:
        host_ws.receive_json()
        player_ws.send_json({"type": "join", "participant_token": alex["participant_token"]})
        _drain(player_ws, lambda f: f.get("type") == "joined")

        client.post(
            f"/api/v1/sessions/{seeded['session_id']}/start", headers=seeded["host_headers"]
        )

        host_q = next(
            f
            for f in _drain(host_ws, lambda f: f.get("type") == "question_started")
            if f["type"] == "question_started"
        )["question"]
        player_q = next(
            f
            for f in _drain(player_ws, lambda f: f.get("type") == "question_started")
            if f["type"] == "question_started"
        )["question"]

        assert host_q["id"] == player_q["id"]
        # The host sees the key...
        assert "correct_index" in host_q
        # ...and the player's frame does not carry the field at all.
        assert "correct_index" not in player_q
    finally:
        host_ws.__exit__(None, None, None)
        player_ws.__exit__(None, None, None)


def test_host_sees_the_leaderboard_update_live(client, seeded) -> None:
    """The host screen is a socket, not a poller — standings arrive unprompted."""
    host_ws = _host_socket(client, seeded["join_code"], seeded["host_token"])
    try:
        host_ws.receive_json()
        _join(client, seeded["join_code"], "Alex")

        def shows_alex(frame: dict) -> bool:
            return frame.get("type") == "leaderboard" and any(
                e["display_name"] == "Alex" for e in frame["entries"]
            )

        assert any(shows_alex(f) for f in _drain(host_ws, shows_alex))
    finally:
        host_ws.__exit__(None, None, None)


def test_host_cannot_answer(client, seeded) -> None:
    """A host connection has no participant, so there is nothing an answer could belong to.

    Enforced by the protocol rather than by hiding a button in the UI (docs/11 §2).
    """
    alex = _join(client, seeded["join_code"], "Alex")
    host_ws = _host_socket(client, seeded["join_code"], seeded["host_token"])
    try:
        host_ws.receive_json()
        client.post(
            f"/api/v1/sessions/{seeded['session_id']}/start", headers=seeded["host_headers"]
        )
        question = next(
            f
            for f in _drain(host_ws, lambda f: f.get("type") == "question_started")
            if f["type"] == "question_started"
        )["question"]

        host_ws.send_json({"type": "answer", "question_id": question["id"], "choice_index": 0})
        # Ignored, not acted on: no answer_result comes back...
        frames = _drain(host_ws, lambda f: f.get("type") == "answer_result", timeout=1.5)
        assert not any(f.get("type") == "answer_result" for f in frames)
    finally:
        host_ws.__exit__(None, None, None)

    # ...and the session still has exactly one participant, the real player.
    board = client.get(f"/api/v1/sessions/{seeded['session_id']}/leaderboard").json()
    assert board["participant_count"] == 1
    assert [e["display_name"] for e in board["entries"]] == ["Alex"]
    assert alex["participant"]["display_name"] == "Alex"


def test_host_on_unknown_code(client, seeded) -> None:
    with client.websocket_connect(WS_URL) as ws:
        ws.send_json({"type": "join_host", "join_code": "ZZZZZZ", "host_token": "ht_x"})
        frame = ws.receive_json()
    assert frame["type"] == "error"
    assert frame["code"] == "session_not_found"


def test_hosts_are_not_counted_as_players(client, seeded) -> None:
    import uuid as _uuid

    from app.realtime.hub import get_hub

    session_id = _uuid.UUID(seeded["session_id"])
    alex = _join(client, seeded["join_code"], "Alex")

    host_ws = _host_socket(client, seeded["join_code"], seeded["host_token"])
    player_ws = client.websocket_connect(WS_URL).__enter__()
    try:
        host_ws.receive_json()
        player_ws.send_json({"type": "join", "participant_token": alex["participant_token"]})
        _drain(player_ws, lambda f: f.get("type") == "joined")

        assert get_hub().room_size(session_id) == 2  # host + player
        assert get_hub().player_count(session_id) == 1  # the host is watching, not playing
    finally:
        host_ws.__exit__(None, None, None)
        player_ws.__exit__(None, None, None)
