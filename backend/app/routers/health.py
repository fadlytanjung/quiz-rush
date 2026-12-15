"""Health and metrics (docs/04 §1.7)."""

from __future__ import annotations

import logging

from fastapi import APIRouter, Response
from sqlalchemy import text

from app.core import metrics
from app.core.deps import SessionDep
from app.providers.redis import redis_healthy
from app.schemas.quiz import HealthResponse

log = logging.getLogger(__name__)

router = APIRouter(tags=["health"])


@router.get("/health", response_model=HealthResponse)
async def health() -> HealthResponse:
    """Liveness. Deliberately touches nothing.

    A liveness probe that checks dependencies restarts healthy processes during a dependency
    outage — turning a partial outage into a crash loop.
    """
    return HealthResponse(status="ok")


@router.get("/health/ready", response_model=HealthResponse)
async def ready(session: SessionDep, response: Response) -> HealthResponse:
    """Readiness, reporting each dependency separately.

    Postgres down → 503, we genuinely cannot serve. Redis down → `degraded` with a 200, because
    the system is designed to survive it; evicting every instance because a *cache* is down
    would convert a partial outage into a total one (docs/05 §5.4).
    """
    postgres = True
    try:
        await session.execute(text("SELECT 1"))
    except Exception:  # noqa: BLE001
        log.warning("readiness: postgres unreachable", exc_info=True)
        postgres = False

    redis_ok = await redis_healthy()

    if not postgres:
        response.status_code = 503
        return HealthResponse(status="unready", postgres=False, redis=redis_ok)

    return HealthResponse(status="ok" if redis_ok else "degraded", postgres=True, redis=redis_ok)


@router.get("/metrics", include_in_schema=False)
async def prometheus_metrics() -> Response:
    return Response(content=metrics.render(), media_type="text/plain; version=0.0.4")
