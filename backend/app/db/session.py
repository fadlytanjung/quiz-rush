"""Engine and session lifecycle.

The engine is a module-level singleton created at startup and disposed at shutdown, so pooling
actually pools across requests.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from app.core.config import get_settings

_engine: AsyncEngine | None = None
_sessionmaker: async_sessionmaker[AsyncSession] | None = None


def asyncpg_url(url: str) -> str:
    """Force the async driver.

    The app uses asyncpg, but `DATABASE_URL` arrives from many places (a secret, Cloud SQL, a
    developer's shell) as bare `postgresql://` or `+psycopg2`. Both break
    `create_async_engine`, so normalise rather than making every caller remember.
    """
    for prefix in (
        "postgresql+psycopg2://",
        "postgresql+psycopg://",
        "postgresql://",
        "postgres://",
    ):
        if url.startswith(prefix):
            return "postgresql+asyncpg://" + url[len(prefix) :]
    return url


def init_engine() -> None:
    global _engine, _sessionmaker
    if _engine is not None:
        return
    settings = get_settings()
    _engine = create_async_engine(
        asyncpg_url(settings.database_url),
        echo=settings.db_echo,
        pool_size=settings.db_pool_size,
        max_overflow=settings.db_max_overflow,
        pool_pre_ping=True,  # a pooler or a failover can leave dead connections in the pool
        future=True,
        # A transaction-mode pooler (PgBouncer, the Cloud SQL proxy) cannot reuse asyncpg's
        # prepared statements — it hands the next statement to a different backend. Disabling the
        # cache is the documented fix and costs little; a specific failure we have hit before.
        connect_args={"statement_cache_size": 0},
    )
    _sessionmaker = async_sessionmaker(_engine, expire_on_commit=False, autoflush=False)


async def dispose_engine() -> None:
    global _engine, _sessionmaker
    if _engine is not None:
        await _engine.dispose()
    _engine, _sessionmaker = None, None


def get_engine() -> AsyncEngine:
    assert _engine is not None, "engine not initialised — call init_engine() first"
    return _engine


async def get_session() -> AsyncIterator[AsyncSession]:
    """FastAPI dependency. One session per request, rolled back on an unhandled exception."""
    assert _sessionmaker is not None, "engine not initialised"
    async with _sessionmaker() as session:
        try:
            yield session
        except Exception:
            await session.rollback()
            raise


@asynccontextmanager
async def session_scope() -> AsyncIterator[AsyncSession]:
    """Standalone session for WebSocket handlers, background tasks and scripts.

    A WebSocket lives for minutes; holding one session open for its whole life would pin a pooled
    connection while doing nothing. Handlers open a short scope per operation instead.
    """
    assert _sessionmaker is not None, "engine not initialised"
    async with _sessionmaker() as session:
        try:
            yield session
        except Exception:
            await session.rollback()
            raise
