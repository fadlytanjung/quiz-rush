"""F1 and F3 — joining by code, and the host-controlled lifecycle. REST surface."""

from __future__ import annotations

import uuid

import pytest

# ── F1: join ────────────────────────────────────────────────────────────────────────────────


def test_join_by_code(client, seeded) -> None:
    """AC-1: a valid code returns a token, a session snapshot and the standings."""
    response = client.post(
        "/api/v1/sessions/join",
        json={"join_code": seeded["join_code"], "display_name": "Alex"},
    )
    assert response.status_code == 200, response.text
    body = response.json()

    assert body["participant"]["display_name"] == "Alex"
    assert body["participant"]["score"] == 0
    assert body["participant_token"].startswith("pt_")
    assert body["session"]["join_code"] == seeded["join_code"]
    assert body["session"]["status"] == "lobby"
    assert body["session"]["question_count"] == 3
    # A lobby session has no open question, and nothing to reveal.
    assert body["question"] is None
    assert body["leaderboard"]["entries"][0]["display_name"] == "Alex"


def test_join_unknown_code(client, seeded) -> None:
    """AC-2: an unknown code is a clean 404, never a 500."""
    response = client.post(
        "/api/v1/sessions/join", json={"join_code": "ZZZZZZ", "display_name": "Alex"}
    )
    assert response.status_code == 404
    assert response.json()["error"]["code"] == "session_not_found"
    # Every error carries the request id, so a user report maps to one log query.
    assert response.json()["error"]["request_id"]


def test_join_ended_session(client, seeded) -> None:
    """AC-3: joining a finished session says so, rather than pretending it never existed."""
    client.post(f"/api/v1/sessions/{seeded['session_id']}/end", headers=seeded["host_headers"])
    response = client.post(
        "/api/v1/sessions/join",
        json={"join_code": seeded["join_code"], "display_name": "Alex"},
    )
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "session_ended"


def test_duplicate_name_rejected(client, seeded) -> None:
    """AC-4: names are unique per session, case-insensitively."""
    first = client.post(
        "/api/v1/sessions/join",
        json={"join_code": seeded["join_code"], "display_name": "Alex"},
    )
    assert first.status_code == 200

    # Different case, same name — the functional unique index must still catch it.
    second = client.post(
        "/api/v1/sessions/join",
        json={"join_code": seeded["join_code"], "display_name": "aLeX"},
    )
    assert second.status_code == 409
    assert second.json()["error"]["code"] == "name_taken"


def test_same_name_different_sessions(client, seeded) -> None:
    """AC-5: uniqueness is scoped to the session — two rooms may both contain an Alex."""
    other = client.post("/api/v1/sessions", json={"quiz_id": seeded["quiz_id"]}).json()

    first = client.post(
        "/api/v1/sessions/join",
        json={"join_code": seeded["join_code"], "display_name": "Alex"},
    )
    second = client.post(
        "/api/v1/sessions/join",
        json={"join_code": other["session"]["join_code"], "display_name": "Alex"},
    )
    assert first.status_code == 200
    assert second.status_code == 200
    assert first.json()["participant"]["id"] != second.json()["participant"]["id"]


def test_join_code_case_insensitive(client, seeded) -> None:
    """AC-6: codes are read aloud, so input case cannot matter."""
    response = client.post(
        "/api/v1/sessions/join",
        json={"join_code": seeded["join_code"].lower(), "display_name": "Alex"},
    )
    assert response.status_code == 200
    assert response.json()["session"]["join_code"] == seeded["join_code"]


def test_session_full(client, seeded) -> None:
    """AC-7: admission control is enforced at join, before any socket is opened."""
    small = client.post(
        "/api/v1/sessions", json={"quiz_id": seeded["quiz_id"], "max_participants": 2}
    ).json()
    code = small["session"]["join_code"]

    for name in ("One", "Two"):
        assert (
            client.post(
                "/api/v1/sessions/join", json={"join_code": code, "display_name": name}
            ).status_code
            == 200
        )

    third = client.post("/api/v1/sessions/join", json={"join_code": code, "display_name": "Three"})
    assert third.status_code == 409
    assert third.json()["error"]["code"] == "session_full"


def test_blank_name_rejected(client, seeded) -> None:
    response = client.post(
        "/api/v1/sessions/join",
        json={"join_code": seeded["join_code"], "display_name": "   "},
    )
    assert response.status_code == 422


def test_get_session_snapshot(client, seeded) -> None:
    response = client.get(f"/api/v1/sessions/{seeded['join_code']}")
    assert response.status_code == 200
    assert response.json()["status"] == "lobby"
    assert client.get("/api/v1/sessions/ZZZZZZ").status_code == 404


def test_ended_session_releases_its_code(client, seeded) -> None:
    """The partial unique index is what allows code reuse (docs/03 §2.3).

    Without the `WHERE status <> 'ended'` predicate a six-character space would be permanently
    consumed by history, so this is a capacity property rather than a cosmetic one. Codes are
    randomly allocated, so we assert the constraint directly: the same code must be insertable
    once the old session is ended, and must NOT be while it is live.
    """
    import psycopg2

    from tests.conftest import TEST_DB

    code = seeded["join_code"]
    conn = psycopg2.connect(TEST_DB.replace("postgresql+asyncpg://", "postgresql://"))
    conn.autocommit = True

    def insert_with_code() -> None:
        with conn.cursor() as cur:
            cur.execute(
                "INSERT INTO quiz_sessions (id, quiz_id, join_code, status, host_token_hash) "
                "VALUES (%s, %s, %s, 'lobby', 'x')",
                (str(uuid.uuid4()), seeded["quiz_id"], code),
            )

    try:
        # While the original session is live, the code is taken.
        with pytest.raises(psycopg2.errors.UniqueViolation):
            insert_with_code()

        client.post(f"/api/v1/sessions/{seeded['session_id']}/end", headers=seeded["host_headers"])

        # Once ended, the code is free again.
        insert_with_code()
    finally:
        conn.close()


# ── F3: lifecycle ───────────────────────────────────────────────────────────────────────────


def test_start_session(client, seeded) -> None:
    """AC-1: start moves lobby -> active and opens question 0."""
    response = client.post(
        f"/api/v1/sessions/{seeded['session_id']}/start", headers=seeded["host_headers"]
    )
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "active"
    assert body["current_question_index"] == 0
    assert body["question_started_at"] is not None


def test_next_question(client, seeded) -> None:
    """AC-2: next advances the index and re-stamps the server clock."""
    client.post(f"/api/v1/sessions/{seeded['session_id']}/start", headers=seeded["host_headers"])
    first = client.get(f"/api/v1/sessions/{seeded['join_code']}").json()["question_started_at"]

    response = client.post(
        f"/api/v1/sessions/{seeded['session_id']}/next", headers=seeded["host_headers"]
    )
    assert response.status_code == 200
    assert response.json()["current_question_index"] == 1
    assert response.json()["question_started_at"] != first


def test_next_past_last_ends_session(client, seeded) -> None:
    """AC-3: a host never has to remember how many questions a quiz had."""
    client.post(f"/api/v1/sessions/{seeded['session_id']}/start", headers=seeded["host_headers"])
    for _ in range(2):
        client.post(f"/api/v1/sessions/{seeded['session_id']}/next", headers=seeded["host_headers"])
    final = client.post(
        f"/api/v1/sessions/{seeded['session_id']}/next", headers=seeded["host_headers"]
    )
    assert final.status_code == 200
    assert final.json()["status"] == "ended"


def test_host_token_required(client, seeded) -> None:
    """AC-4: host endpoints are closed without the bearer token."""
    session_id = seeded["session_id"]
    for path in ("start", "next", "end"):
        assert client.post(f"/api/v1/sessions/{session_id}/{path}").status_code == 403

    wrong_token = f"ht_{uuid.uuid4().hex}"  # well-formed, never issued
    bad = {"Authorization": f"Bearer {wrong_token}"}
    assert client.post(f"/api/v1/sessions/{session_id}/start", headers=bad).status_code == 403


def test_host_token_of_another_session_is_rejected(client, seeded) -> None:
    """A host token authorises exactly one session, not the host in general."""
    other = client.post("/api/v1/sessions", json={"quiz_id": seeded["quiz_id"]}).json()
    response = client.post(
        f"/api/v1/sessions/{seeded['session_id']}/start",
        headers={"Authorization": f"Bearer {other['host_token']}"},
    )
    assert response.status_code == 403


def test_double_start_rejected(client, seeded) -> None:
    """AC-5: restarting an active session would reset the clock mid-question for everyone."""
    headers = seeded["host_headers"]
    assert (
        client.post(f"/api/v1/sessions/{seeded['session_id']}/start", headers=headers).status_code
        == 200
    )

    second = client.post(f"/api/v1/sessions/{seeded['session_id']}/start", headers=headers)
    assert second.status_code == 409
    assert second.json()["error"]["code"] == "invalid_state"


def test_end_is_idempotent(client, seeded) -> None:
    """Ending twice is not an error — a host double-clicking must not see a failure."""
    headers = seeded["host_headers"]
    assert (
        client.post(f"/api/v1/sessions/{seeded['session_id']}/end", headers=headers).status_code
        == 200
    )
    assert (
        client.post(f"/api/v1/sessions/{seeded['session_id']}/end", headers=headers).status_code
        == 200
    )


def test_unknown_session_id(client, seeded) -> None:
    response = client.post(f"/api/v1/sessions/{uuid.uuid4()}/start", headers=seeded["host_headers"])
    assert response.status_code == 404


def test_create_session_unknown_quiz(client, seeded) -> None:
    assert client.post("/api/v1/sessions", json={"quiz_id": str(uuid.uuid4())}).status_code == 404


def test_list_quizzes(client, seeded) -> None:
    response = client.get("/api/v1/quizzes")
    assert response.status_code == 200
    quizzes = response.json()
    assert any(q["id"] == seeded["quiz_id"] and q["question_count"] == 3 for q in quizzes)
