"""Test fixtures.

Two styles, deliberately:

- `client` / `ws_client` use Starlette's `TestClient`, which runs the real lifespan. WebSocket
  tests need the hub's flush loop actually running, so they get the real app, not a stub.
- `db` gives an async session for repository and service tests.

Everything runs against a real Postgres (`quizrush_test`), created and migrated once per
session. Repositories are not mocked — the guarantees we care about (a unique constraint, an
ON CONFLICT, an index ordering) exist only in the database, so a mock would test nothing.
"""

from __future__ import annotations

import asyncio
import os
import subprocess
import uuid
from collections.abc import AsyncIterator, Iterator

import pytest


def _default_test_db() -> str:
    """`quizrush_test` on the server the dev `DATABASE_URL` points at.

    Read from the environment or `backend/.env` (which `make setup` creates), so the local
    credentials live in exactly one place and never in this file.
    """
    from sqlalchemy.engine import make_url

    from app.core.config import Settings

    dev = make_url(Settings().database_url)
    test = dev.set(drivername="postgresql+asyncpg", database="quizrush_test")
    return test.render_as_string(hide_password=False)


# Point the app at the test database BEFORE anything imports settings.
# TEST_DATABASE_URL overrides the derived default outright.
TEST_DB = os.environ.get("TEST_DATABASE_URL") or _default_test_db()
os.environ["DATABASE_URL"] = TEST_DB
os.environ["ENV"] = "test"
os.environ["APP_SECRET"] = "test-secret"
# Short flush interval so realtime assertions do not spend their time sleeping.
os.environ["LEADERBOARD_FLUSH_MS"] = "50"

# Optional features are OFF by default in tests, regardless of what the developer's `.env`
# happens to contain. Without this, "is admin disabled when unconfigured?" passed or failed
# depending on whose machine ran it — and a test that depends on local env is not a test.
# `test_admin.py` switches admin on explicitly for the cases that need it.
os.environ["ADMIN_PASSWORD"] = ""
os.environ["GEMINI_API_KEY"] = ""

from sqlalchemy.ext.asyncio import (  # noqa: E402
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from app.core.config import get_settings  # noqa: E402
from app.models import Question, Quiz, QuizSession, SessionStatus  # noqa: E402

pytest_plugins = ("pytest_asyncio",)


def _admin_url() -> str:
    return TEST_DB.replace("+asyncpg", "+psycopg2").rsplit("/", 1)[0] + "/postgres"


@pytest.fixture(scope="session", autouse=True)
def _database() -> Iterator[None]:
    """Create the test database and run the real migrations.

    Migrations rather than `metadata.create_all`: the partial unique index, the functional
    case-insensitive index and the check constraints are the things under test, and running the
    migration path proves the schema we actually ship produces them.
    """
    import psycopg2
    from psycopg2.extensions import ISOLATION_LEVEL_AUTOCOMMIT

    admin = psycopg2.connect(_admin_url().replace("postgresql+psycopg2://", "postgresql://"))
    admin.set_isolation_level(ISOLATION_LEVEL_AUTOCOMMIT)
    with admin.cursor() as cur:
        cur.execute("DROP DATABASE IF EXISTS quizrush_test WITH (FORCE)")
        cur.execute("CREATE DATABASE quizrush_test")
    admin.close()

    env = {**os.environ, "DATABASE_URL": TEST_DB}
    subprocess.run(["alembic", "upgrade", "head"], check=True, env=env, capture_output=True)
    yield


@pytest.fixture(scope="session")
def event_loop() -> Iterator[asyncio.AbstractEventLoop]:
    loop = asyncio.new_event_loop()
    yield loop
    loop.close()


@pytest.fixture
async def engine():
    eng = create_async_engine(TEST_DB, connect_args={"statement_cache_size": 0})
    yield eng
    await eng.dispose()


@pytest.fixture
async def db(engine) -> AsyncIterator[AsyncSession]:
    """A session against a clean database.

    Tables are truncated rather than wrapped in a rollback: the services under test commit, and
    a SAVEPOINT dance to undo their commits would change the very behaviour we are asserting on.
    """
    async with engine.begin() as conn:
        from sqlalchemy import text

        await conn.execute(
            text(
                "TRUNCATE answers, participants, quiz_sessions, questions, quizzes "
                "RESTART IDENTITY CASCADE"
            )
        )
    maker = async_sessionmaker(engine, expire_on_commit=False, autoflush=False)
    async with maker() as session:
        yield session


@pytest.fixture
def settings():
    get_settings.cache_clear()
    return get_settings()


# ── Domain builders ─────────────────────────────────────────────────────────────────────────


async def make_quiz(
    db: AsyncSession,
    *,
    questions: int = 3,
    base_points: int = 100,
    speed_bonus_max: int = 50,
    time_limit: int = 20,
) -> Quiz:
    quiz = Quiz(
        title=f"Test quiz {uuid.uuid4().hex[:6]}",
        base_points=base_points,
        speed_bonus_max=speed_bonus_max,
    )
    db.add(quiz)
    await db.flush()
    for i in range(questions):
        db.add(
            Question(
                quiz_id=quiz.id,
                position=i,
                prompt=f"Question {i}?",
                choices=["a", "b", "c", "d"],
                # A varying key, so a test that always answers 0 cannot pass by accident.
                correct_index=i % 4,
                time_limit_seconds=time_limit,
                explanation=f"Because {i}.",
            )
        )
    await db.commit()
    await db.refresh(quiz)
    return quiz


async def make_session(
    db: AsyncSession,
    quiz: Quiz,
    *,
    code: str | None = None,
    status: str = SessionStatus.LOBBY,
    max_participants: int = 500,
) -> tuple[QuizSession, str]:
    from app.core.security import generate_join_code, hash_host_token, mint_host_token

    host_token = mint_host_token()
    quiz_session = QuizSession(
        quiz_id=quiz.id,
        join_code=code or generate_join_code(),
        status=status,
        host_token_hash=hash_host_token(host_token),
        max_participants=max_participants,
    )
    db.add(quiz_session)
    await db.commit()
    await db.refresh(quiz_session)
    return quiz_session, host_token


# ── App-level fixtures ──────────────────────────────────────────────────────────────────────


@pytest.fixture
def client(_database) -> Iterator:
    """A `TestClient` running the real lifespan — engine, Redis (if present), bus, hub."""
    from starlette.testclient import TestClient

    from app.core.config import get_settings as _gs
    from app.main import create_app
    from app.realtime.bus import reset_bus
    from app.realtime.hub import reset_hub

    _gs.cache_clear()
    app = create_app()
    with TestClient(app) as test_client:
        _truncate_sync()
        yield test_client

    asyncio.run(_reset_singletons(reset_bus, reset_hub))


async def _reset_singletons(reset_bus, reset_hub) -> None:
    await reset_hub()
    await reset_bus()


def _truncate_sync() -> None:
    import psycopg2

    conn = psycopg2.connect(TEST_DB.replace("postgresql+asyncpg://", "postgresql://"))
    conn.autocommit = True
    with conn.cursor() as cur:
        cur.execute(
            "TRUNCATE answers, participants, quiz_sessions, questions, quizzes "
            "RESTART IDENTITY CASCADE"
        )
    conn.close()


@pytest.fixture
def seeded(client) -> dict:
    """A quiz plus a live session, created through the real API.

    Going through the API rather than inserting rows means every test starts from a state the
    product can actually reach.
    """
    import psycopg2

    conn = psycopg2.connect(TEST_DB.replace("postgresql+asyncpg://", "postgresql://"))
    conn.autocommit = True
    quiz_id = str(uuid.uuid4())
    with conn.cursor() as cur:
        cur.execute(
            "INSERT INTO quizzes (id, title, base_points, speed_bonus_max) "
            "VALUES (%s, %s, 100, 50)",
            (quiz_id, "API test quiz"),
        )
        for i in range(3):
            cur.execute(
                "INSERT INTO questions "
                "(id, quiz_id, position, prompt, choices, correct_index, time_limit_seconds) "
                "VALUES (%s, %s, %s, %s, %s::jsonb, %s, 20)",
                (str(uuid.uuid4()), quiz_id, i, f"Q{i}?", '["a","b","c","d"]', i % 4),
            )
    conn.close()

    response = client.post("/api/v1/sessions", json={"quiz_id": quiz_id})
    assert response.status_code == 201, response.text
    body = response.json()
    return {
        "quiz_id": quiz_id,
        "session": body["session"],
        "session_id": body["session"]["id"],
        "join_code": body["session"]["join_code"],
        "host_token": body["host_token"],
        "host_headers": {"Authorization": f"Bearer {body['host_token']}"},
    }
