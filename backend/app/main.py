"""Application factory and lifespan.

Startup order matters and is not arbitrary:

    1. Postgres      — no fallback. Without it we cannot score, so failure here is fatal.
    2. Redis         — optional. Failure degrades (ADR-004), it does not stop us.
    3. Bus           — chooses its transport based on whether step 2 succeeded.
    4. Hub           — subscribes to the bus and starts its flush and ping loops.

Shutdown is the reverse, so no component is torn down while another is still publishing to it.
"""

from __future__ import annotations

import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.core.config import get_settings
from app.core.errors import install_exception_handlers
from app.core.logging import configure_logging
from app.core.middleware import MetricsMiddleware, RequestIdMiddleware
from app.db.session import dispose_engine, init_engine, session_scope
from app.providers.redis import close_redis, get_redis, init_redis
from app.realtime.bus import init_bus, reset_bus
from app.realtime.hub import init_hub, reset_hub
from app.repositories.leaderboard_repo import build_leaderboard_store
from app.repositories.session_repo import SessionRepo
from app.routers import admin, health, sessions, stream
from app.services.leaderboard_service import LeaderboardService
from app.services.simulation import init_simulation, reset_simulation

log = logging.getLogger(__name__)

API_PREFIX = "/api/v1"


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings = get_settings()
    configure_logging(level=settings.log_level, json_output=settings.log_json)

    init_engine()
    await init_redis(settings)

    bus = init_bus(settings)
    hub = init_hub(settings)
    hub.set_renderer(_make_renderer(settings))
    bus.subscribe(hub.handle_bus_event)
    # Simulated participants answer by reacting to `question_started` on the bus, exactly
    # like a client would — not on a timer that knows the schedule (docs/10 §4).
    init_simulation(settings, bus)

    try:
        await bus.start()
    except Exception:  # noqa: BLE001 — degrade to in-process fan-out, never block startup
        log.warning("bus start failed; realtime is single-instance only", exc_info=True)
    await hub.start()

    log.info(
        "started",
        extra={
            "env": settings.env,
            "redis": bool(get_redis()),
            "flush_ms": settings.leaderboard_flush_ms,
            "admin": settings.admin_enabled,
            "generation": settings.generation_enabled,
        },
    )
    yield

    await hub.stop()
    await reset_simulation()
    await reset_hub()
    await reset_bus()
    await close_redis()
    await dispose_engine()
    log.info("stopped")


def _make_renderer(settings):
    """Bridge the hub to the leaderboard service.

    The hub must not import `services` — dependencies point one way (docs/01 §3.3). Injecting a
    closure at startup is the seam that keeps it that way, and it opens its own short-lived DB
    session so a flush never borrows a request's.
    """

    async def render(session_id, needing_ranks):
        async with session_scope() as db:
            quiz_session = await SessionRepo(db).get(session_id)
            if quiz_session is None:
                from app.realtime.hub import LeaderboardRender

                return LeaderboardRender(version=0, participant_count=0, entries=[])
            service = LeaderboardService(
                db, build_leaderboard_store(get_redis(), settings), settings
            )
            return await service.render(quiz_session, needing_ranks)

    return render


def create_app() -> FastAPI:
    settings = get_settings()

    if settings.is_prod and settings.app_secret == "dev-secret-change-me":
        # Refuse to boot rather than sign every participant token with a public default — a
        # misconfiguration that would be silent and total.
        raise RuntimeError("APP_SECRET must be set in production")

    app = FastAPI(
        title="QuizRush API",
        version="0.1.0",
        description="Real-time vocabulary quiz server. See docs/04-api-contract.md.",
        lifespan=lifespan,
        docs_url=None if settings.is_prod else "/docs",
        redoc_url=None,
    )

    # Starlette runs middleware in reverse add-order, so the request-id middleware is added last
    # to run first — everything downstream, including the metrics logger, needs the id set.
    app.add_middleware(MetricsMiddleware)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=[o.strip() for o in settings.frontend_origin.split(",") if o.strip()],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
        expose_headers=["X-Request-ID"],
    )
    app.add_middleware(RequestIdMiddleware)

    install_exception_handlers(app)

    for router in (health, sessions, stream, admin):
        app.include_router(router.router, prefix=API_PREFIX)

    return app


app = create_app()
