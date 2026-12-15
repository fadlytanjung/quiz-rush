"""FastAPI dependencies.

Annotated aliases so route signatures stay short and every route gets its collaborators the same
way.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import Depends, Header
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import errors
from app.core.config import Settings, get_settings
from app.db.session import get_session
from app.providers.redis import get_redis
from app.realtime.bus import EventBus, get_bus
from app.repositories.leaderboard_repo import LeaderboardStore, build_leaderboard_store
from app.services.session_service import SessionService

SessionDep = Annotated[AsyncSession, Depends(get_session)]
SettingsDep = Annotated[Settings, Depends(get_settings)]


def get_store(settings: SettingsDep) -> LeaderboardStore:
    return build_leaderboard_store(get_redis(), settings)


StoreDep = Annotated[LeaderboardStore, Depends(get_store)]
BusDep = Annotated[EventBus, Depends(get_bus)]


def get_session_service(
    session: SessionDep, settings: SettingsDep, store: StoreDep, bus: BusDep
) -> SessionService:
    return SessionService(session, settings=settings, store=store, bus=bus)


SessionServiceDep = Annotated[SessionService, Depends(get_session_service)]


def require_admin(
    settings: SettingsDep, authorization: Annotated[str | None, Header()] = None
) -> bool:
    """Gate every admin route.

    Two failure modes, kept distinct because they need different fixes: the API being switched
    off (an operator sets `ADMIN_PASSWORD`) versus a bad token (the user logs in again).
    """
    from app.core.security import verify_admin_token

    if not settings.admin_enabled:
        raise errors.forbidden("The admin API is disabled on this deployment.")

    token = _bearer(authorization)
    if not verify_admin_token(token, settings):
        raise errors.AppError("unauthenticated", "Admin session expired. Log in again.", 401)
    return True


AdminDep = Annotated[bool, Depends(require_admin)]


def _bearer(authorization: str | None) -> str | None:
    if not authorization:
        return None
    scheme, _, token = authorization.partition(" ")
    if scheme.lower() != "bearer" or not token:
        return None
    return token.strip()


def host_token(
    authorization: Annotated[str | None, Header()] = None,
) -> str | None:
    """Extract a host token from `Authorization: Bearer ...`.

    Returns None rather than raising — the service compares it against the session's stored
    hash, so an absent token and a wrong one produce the same `403` and leak nothing about
    whether the session exists.
    """
    return _bearer(authorization)


HostTokenDep = Annotated[str | None, Depends(host_token)]
