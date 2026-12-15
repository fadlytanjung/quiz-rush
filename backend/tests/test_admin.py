"""F11, F12 — the admin API: auth, quiz management, session control, simulated players."""

from __future__ import annotations

import uuid

import pytest

ADMIN_PASSWORD = "test-admin-pw"


@pytest.fixture
def admin_client(_database, monkeypatch):
    """A `TestClient` with the admin API switched on."""
    import os

    from starlette.testclient import TestClient

    from app.core.config import get_settings
    from app.main import create_app
    from app.realtime.bus import reset_bus
    from app.realtime.hub import reset_hub
    from app.services.simulation import reset_simulation
    from tests.conftest import _truncate_sync

    monkeypatch.setitem(os.environ, "ADMIN_PASSWORD", ADMIN_PASSWORD)
    get_settings.cache_clear()

    app = create_app()
    with TestClient(app) as client:
        _truncate_sync()
        yield client

    import asyncio

    async def _reset():
        await reset_simulation()
        await reset_hub()
        await reset_bus()

    asyncio.run(_reset())
    get_settings.cache_clear()


@pytest.fixture
def admin_headers(admin_client) -> dict:
    response = admin_client.post("/api/v1/admin/login", json={"password": ADMIN_PASSWORD})
    assert response.status_code == 200, response.text
    return {"Authorization": f"Bearer {response.json()['admin_token']}"}


@pytest.fixture
def quiz_id(admin_client, admin_headers) -> str:
    quiz = admin_client.post(
        "/api/v1/admin/quizzes",
        json={"title": "Admin test quiz", "description": "d"},
        headers=admin_headers,
    ).json()
    admin_client.post(
        f"/api/v1/admin/quizzes/{quiz['id']}/questions",
        json={
            "questions": [
                {
                    "prompt": f"Q{i}?",
                    "choices": ["a", "b", "c", "d"],
                    "correct_index": i % 4,
                    "time_limit_seconds": 20,
                }
                for i in range(3)
            ]
        },
        headers=admin_headers,
    )
    return quiz["id"]


# ── F11: authentication ─────────────────────────────────────────────────────────────────────


def test_capabilities_is_public(admin_client) -> None:
    """The login screen needs to know whether admin exists before it can log in."""
    response = admin_client.get("/api/v1/admin/capabilities")
    assert response.status_code == 200
    body = response.json()
    assert body["admin_enabled"] is True
    assert "generation_enabled" in body
    assert "simulation_max_bots" in body


def test_login_succeeds_with_the_right_password(admin_client) -> None:
    response = admin_client.post("/api/v1/admin/login", json={"password": ADMIN_PASSWORD})
    assert response.status_code == 200
    assert response.json()["admin_token"].startswith("ad_")


def test_login_rejects_the_wrong_password(admin_client) -> None:
    response = admin_client.post("/api/v1/admin/login", json={"password": "wrong"})
    assert response.status_code == 403
    assert response.json()["error"]["code"] == "forbidden"


def test_admin_routes_require_a_token(admin_client) -> None:
    assert admin_client.get("/api/v1/admin/quizzes").status_code == 401
    assert admin_client.get("/api/v1/admin/sessions").status_code == 401
    assert admin_client.post("/api/v1/admin/quizzes", json={"title": "x"}).status_code == 401
    # A forged token must fail the signature check, not merely the shape check.
    forged = f"ad_{uuid.uuid4().hex}.{uuid.uuid4().hex}"
    assert (
        admin_client.get(
            "/api/v1/admin/quizzes", headers={"Authorization": f"Bearer {forged}"}
        ).status_code
        == 401
    )


def test_a_participant_token_is_not_an_admin_token(admin_client, admin_headers, quiz_id) -> None:
    """The prefixes differ, so one credential can never be presented as the other."""
    created = admin_client.post(
        f"/api/v1/admin/sessions?quiz_id={quiz_id}", headers=admin_headers
    ).json()
    joined = admin_client.post(
        "/api/v1/sessions/join",
        json={"join_code": created["session"]["join_code"], "display_name": "Alex"},
    ).json()

    response = admin_client.get(
        "/api/v1/admin/quizzes",
        headers={"Authorization": f"Bearer {joined['participant_token']}"},
    )
    assert response.status_code == 401


def test_admin_disabled_by_default(client) -> None:
    """The default `client` fixture has no ADMIN_PASSWORD — the API must be off.

    An admin surface that ships enabled with a known password would be worse than none, so the
    safe state is the default one.
    """
    assert client.get("/api/v1/admin/capabilities").json()["admin_enabled"] is False
    assert client.post("/api/v1/admin/login", json={"password": ""}).status_code == 403
    assert client.get("/api/v1/admin/quizzes").status_code == 403


# ── F11: quiz management ────────────────────────────────────────────────────────────────────


def test_create_and_list_quizzes(admin_client, admin_headers) -> None:
    created = admin_client.post(
        "/api/v1/admin/quizzes",
        json={"title": "My quiz", "description": "About things", "base_points": 200},
        headers=admin_headers,
    )
    assert created.status_code == 201
    assert created.json()["base_points"] == 200

    listed = admin_client.get("/api/v1/admin/quizzes", headers=admin_headers).json()
    assert any(q["title"] == "My quiz" for q in listed)


def test_add_questions_and_read_the_answer_key(admin_client, admin_headers, quiz_id) -> None:
    """The admin view carries `correct_index`; the participant view has no such field."""
    quiz = admin_client.get(f"/api/v1/admin/quizzes/{quiz_id}", headers=admin_headers).json()
    assert quiz["question_count"] == 3
    assert [q["position"] for q in quiz["questions"]] == [0, 1, 2]
    assert all("correct_index" in q for q in quiz["questions"])


def test_questions_append_without_colliding(admin_client, admin_headers, quiz_id) -> None:
    """Positions continue the existing sequence — `uq_questions_quiz_position` would reject a
    restart from zero."""
    response = admin_client.post(
        f"/api/v1/admin/quizzes/{quiz_id}/questions",
        json={"questions": [{"prompt": "Extra?", "choices": ["a", "b"], "correct_index": 1}]},
        headers=admin_headers,
    )
    assert response.status_code == 200
    assert [q["position"] for q in response.json()["questions"]] == [0, 1, 2, 3]


def test_out_of_range_answer_key_is_rejected_readably(admin_client, admin_headers, quiz_id) -> None:
    """A 422 an admin can act on, rather than an IntegrityError from the CHECK constraint."""
    response = admin_client.post(
        f"/api/v1/admin/quizzes/{quiz_id}/questions",
        json={"questions": [{"prompt": "Bad?", "choices": ["a", "b"], "correct_index": 4}]},
        headers=admin_headers,
    )
    assert response.status_code == 422
    assert "out of range" in response.json()["error"]["message"]


def test_deleting_a_question_closes_the_position_gap(admin_client, admin_headers, quiz_id) -> None:
    """A hole in the sequence would end a session early: `next_question` walks by index and
    would find nothing at the gap and conclude the quiz was over."""
    quiz = admin_client.get(f"/api/v1/admin/quizzes/{quiz_id}", headers=admin_headers).json()
    middle = quiz["questions"][1]["id"]

    assert (
        admin_client.delete(
            f"/api/v1/admin/quizzes/{quiz_id}/questions/{middle}", headers=admin_headers
        ).status_code
        == 204
    )

    after = admin_client.get(f"/api/v1/admin/quizzes/{quiz_id}", headers=admin_headers).json()
    assert [q["position"] for q in after["questions"]] == [0, 1]


def test_delete_quiz(admin_client, admin_headers, quiz_id) -> None:
    assert (
        admin_client.delete(f"/api/v1/admin/quizzes/{quiz_id}", headers=admin_headers).status_code
        == 204
    )
    assert (
        admin_client.get(f"/api/v1/admin/quizzes/{quiz_id}", headers=admin_headers).status_code
        == 404
    )


def test_generation_unavailable_without_a_key(admin_client, admin_headers) -> None:
    """No Gemini key configured in tests, so generation must say so rather than 500."""
    response = admin_client.post(
        "/api/v1/admin/quizzes/generate",
        json={"topic": "phrasal verbs", "question_count": 5},
        headers=admin_headers,
    )
    assert response.status_code == 503
    assert response.json()["error"]["code"] == "generation_unavailable"


# ── F11: session control without a host token ───────────────────────────────────────────────


def test_admin_drives_a_session_without_the_host_token(
    admin_client, admin_headers, quiz_id
) -> None:
    """The DX fix: an authenticated admin never needs a credential printed once, hours ago."""
    created = admin_client.post(f"/api/v1/admin/sessions?quiz_id={quiz_id}", headers=admin_headers)
    assert created.status_code == 201
    session_id = created.json()["session"]["id"]

    started = admin_client.post(f"/api/v1/admin/sessions/{session_id}/start", headers=admin_headers)
    assert started.status_code == 200
    assert started.json()["status"] == "active"

    assert (
        admin_client.post(
            f"/api/v1/admin/sessions/{session_id}/next", headers=admin_headers
        ).json()["current_question_index"]
        == 1
    )
    assert (
        admin_client.post(f"/api/v1/admin/sessions/{session_id}/end", headers=admin_headers).json()[
            "status"
        ]
        == "ended"
    )


def test_host_token_path_still_works(admin_client, admin_headers, quiz_id) -> None:
    """The admin bypass must not weaken the per-session credential for a non-admin host."""
    created = admin_client.post(
        f"/api/v1/admin/sessions?quiz_id={quiz_id}", headers=admin_headers
    ).json()
    session_id = created["session"]["id"]

    # No credentials at all is still forbidden.
    assert admin_client.post(f"/api/v1/sessions/{session_id}/start").status_code == 403
    # The host token still authorises.
    assert (
        admin_client.post(
            f"/api/v1/sessions/{session_id}/start",
            headers={"Authorization": f"Bearer {created['host_token']}"},
        ).status_code
        == 200
    )


def test_starting_an_ended_session_says_ended(admin_client, admin_headers, quiz_id) -> None:
    """Regression: an ended session used to report 'already started', sending hosts looking
    for a Stop button that does not exist."""
    created = admin_client.post(
        f"/api/v1/admin/sessions?quiz_id={quiz_id}", headers=admin_headers
    ).json()
    session_id = created["session"]["id"]
    admin_client.post(f"/api/v1/admin/sessions/{session_id}/end", headers=admin_headers)

    response = admin_client.post(
        f"/api/v1/admin/sessions/{session_id}/start", headers=admin_headers
    )
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "session_ended"


def test_sessions_list_hides_ended_by_default(admin_client, admin_headers, quiz_id) -> None:
    created = admin_client.post(
        f"/api/v1/admin/sessions?quiz_id={quiz_id}", headers=admin_headers
    ).json()
    session_id = created["session"]["id"]

    live = admin_client.get("/api/v1/admin/sessions", headers=admin_headers).json()
    assert any(s["id"] == session_id for s in live)

    admin_client.post(f"/api/v1/admin/sessions/{session_id}/end", headers=admin_headers)

    still_live = admin_client.get("/api/v1/admin/sessions", headers=admin_headers).json()
    assert not any(s["id"] == session_id for s in still_live)

    including = admin_client.get(
        "/api/v1/admin/sessions?include_ended=true", headers=admin_headers
    ).json()
    assert any(s["id"] == session_id for s in including)


# ── F12: simulated participants ─────────────────────────────────────────────────────────────


def test_bots_join_as_real_participants(admin_client, admin_headers, quiz_id) -> None:
    """Bots are ordinary participant rows — that is what makes them evidence."""
    created = admin_client.post(
        f"/api/v1/admin/sessions?quiz_id={quiz_id}", headers=admin_headers
    ).json()
    session_id = created["session"]["id"]

    response = admin_client.post(
        f"/api/v1/admin/sessions/{session_id}/bots",
        json={"count": 5, "accuracy": 0.8, "think_seconds": 0.2},
        headers=admin_headers,
    )
    assert response.status_code == 200
    body = response.json()
    assert body["added"] == 5
    assert len(set(body["names"])) == 5  # unique names

    # They appear on the leaderboard immediately, before scoring anything.
    board = admin_client.get(f"/api/v1/sessions/{session_id}/leaderboard").json()
    assert board["participant_count"] == 5

    listed = admin_client.get("/api/v1/admin/sessions", headers=admin_headers).json()
    session = next(s for s in listed if s["id"] == session_id)
    assert session["bot_count"] == 5
    assert session["participant_count"] == 5


def test_bots_do_not_collide_with_a_human_name(admin_client, admin_headers, quiz_id) -> None:
    """The database enforces case-insensitive name uniqueness per session, so a bot batch must
    survive a clash with a human who happens to share a pool name."""
    from app.services.simulation import NAMES

    created = admin_client.post(
        f"/api/v1/admin/sessions?quiz_id={quiz_id}", headers=admin_headers
    ).json()
    session_id = created["session"]["id"]

    # Take every pool name as a human, forcing the suffix path for all of them.
    for name in NAMES:
        admin_client.post(
            "/api/v1/sessions/join",
            json={"join_code": created["session"]["join_code"], "display_name": name},
        )

    response = admin_client.post(
        f"/api/v1/admin/sessions/{session_id}/bots",
        json={"count": 5, "accuracy": 0.5, "think_seconds": 0.2},
        headers=admin_headers,
    )
    assert response.status_code == 200
    assert response.json()["added"] == 5


def test_bots_rejected_on_an_ended_session(admin_client, admin_headers, quiz_id) -> None:
    created = admin_client.post(
        f"/api/v1/admin/sessions?quiz_id={quiz_id}", headers=admin_headers
    ).json()
    session_id = created["session"]["id"]
    admin_client.post(f"/api/v1/admin/sessions/{session_id}/end", headers=admin_headers)

    response = admin_client.post(
        f"/api/v1/admin/sessions/{session_id}/bots",
        json={"count": 3},
        headers=admin_headers,
    )
    assert response.status_code == 409


def test_bots_on_unknown_session(admin_client, admin_headers) -> None:
    response = admin_client.post(
        f"/api/v1/admin/sessions/{uuid.uuid4()}/bots",
        json={"count": 3},
        headers=admin_headers,
    )
    assert response.status_code == 404


def test_clearing_bots_keeps_their_scores(admin_client, admin_headers, quiz_id) -> None:
    """Stopping the bots must not rewrite a leaderboard people are looking at."""
    created = admin_client.post(
        f"/api/v1/admin/sessions?quiz_id={quiz_id}", headers=admin_headers
    ).json()
    session_id = created["session"]["id"]

    admin_client.post(
        f"/api/v1/admin/sessions/{session_id}/bots",
        json={"count": 4, "think_seconds": 0.2},
        headers=admin_headers,
    )
    assert (
        admin_client.delete(
            f"/api/v1/admin/sessions/{session_id}/bots", headers=admin_headers
        ).status_code
        == 204
    )

    board = admin_client.get(f"/api/v1/sessions/{session_id}/leaderboard").json()
    assert board["participant_count"] == 4


@pytest.mark.slow
def test_bots_actually_answer_and_score(admin_client, admin_headers, quiz_id) -> None:
    """F12 AC-4 — the claim that matters.

    The bots must score through the real path. If they end up on the leaderboard with real
    points, the leaderboard and the scoring path both work for simulated and human players
    alike, because there is only one path.
    """
    import time

    created = admin_client.post(
        f"/api/v1/admin/sessions?quiz_id={quiz_id}", headers=admin_headers
    ).json()
    session_id = created["session"]["id"]

    admin_client.post(
        f"/api/v1/admin/sessions/{session_id}/bots",
        # accuracy 1.0 so the assertion is deterministic: every bot must score.
        json={"count": 4, "accuracy": 1.0, "think_seconds": 0.2},
        headers=admin_headers,
    )
    admin_client.post(f"/api/v1/admin/sessions/{session_id}/start", headers=admin_headers)

    deadline = time.time() + 10
    scored = 0
    while time.time() < deadline:
        time.sleep(0.4)
        board = admin_client.get(f"/api/v1/sessions/{session_id}/leaderboard").json()
        scored = sum(1 for e in board["entries"] if e["score"] > 0)
        if scored == 4:
            break

    assert scored == 4, f"only {scored}/4 bots scored"

    # And the scoring invariant holds for them exactly as it does for humans (docs/06 §5).
    import asyncio

    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

    from app.repositories.answer_repo import AnswerRepo
    from tests.conftest import TEST_DB

    async def check_drift():
        engine = create_async_engine(TEST_DB, connect_args={"statement_cache_size": 0})
        maker = async_sessionmaker(engine, expire_on_commit=False)
        async with maker() as db:
            drift = await AnswerRepo(db).score_drift(uuid.UUID(session_id))
        await engine.dispose()
        return drift

    assert asyncio.run(check_drift()) == []
