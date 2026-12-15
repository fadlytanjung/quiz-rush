"""Application settings.

One `Settings` object, loaded from the environment (or an env file). In production the whole
env is stored as a single Secret Manager secret and mounted as a file — point `ENV_FILE` at it
(see `docs/07-deployment.md` §3.2).
"""

import os
from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

BACKEND_DIR = Path(__file__).resolve().parents[2]
ENV_FILE = os.environ.get("ENV_FILE", str(BACKEND_DIR / ".env"))


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=ENV_FILE, env_file_encoding="utf-8", extra="ignore")

    env: str = "development"
    log_level: str = "INFO"
    # Pretty console logs locally, structured JSON in production (docs/06 §3).
    log_json: bool = False

    # ── Postgres ────────────────────────────────────────────────────────────
    # The app uses asyncpg; Alembic swaps to psycopg2 in migrations/env.py. The real value
    # always comes from the env (`.env` locally, the secret in production); the default
    # deliberately carries no credentials.
    database_url: str = "postgresql+asyncpg://localhost:5432/quizrush"
    db_pool_size: int = 10
    db_max_overflow: int = 20
    db_echo: bool = False

    # ── Redis ───────────────────────────────────────────────────────────────
    # Empty → the in-process implementations are used for both the leaderboard store and the
    # event bus. The app is fully functional that way on a single instance (ADR-007), which is
    # what lets the test suite and a fresh clone run with no infrastructure at all.
    redis_url: str = ""
    redis_key_prefix: str = "quizrush"
    # Leaderboard ZSETs and session keys expire after a session goes quiet. Redis is derived
    # state (ADR-004), so an expiry can only ever cost a rebuild, never data.
    redis_ttl_seconds: int = 60 * 60 * 6

    # ── Security ────────────────────────────────────────────────────────────
    # Signs participant tokens and hashes host tokens. MUST be overridden in production;
    # `create_app()` refuses to start with the default when env == "production".
    app_secret: str = "dev-secret-change-me"
    participant_token_ttl_seconds: int = 60 * 60 * 6

    # ── Admin ───────────────────────────────────────────────────────────────
    # EMPTY DISABLES THE ADMIN API ENTIRELY. That is the safe default: an admin surface that
    # ships with a known password is worse than no admin surface, so it must be switched on
    # deliberately rather than switched off deliberately.
    admin_password: str = ""
    admin_token_ttl_seconds: int = 60 * 60 * 12

    # ── AI quiz generation (docs/10) ────────────────────────────────────────
    # Every model call goes through app/providers/llm.py — LangChain structured output driven by
    # a LangGraph graph, never raw REST. Empty key → generation returns 503, everything else
    # keeps working.
    gemini_api_key: str = ""
    gemini_model: str = "gemini-3.1-flash-lite"
    generation_max_questions: int = 20
    generation_timeout_seconds: float = 120.0

    # ── Simulated participants (docs/10 §4) ─────────────────────────────────
    # Demo and load-check tooling: server-side bots that join and answer. Admin-gated, and
    # capped so a stray request cannot mint ten thousand rows.
    simulation_max_bots: int = 50

    # ── Realtime tuning (docs/05 §4) ────────────────────────────────────────
    # How often a dirty session may broadcast. The single most important performance knob:
    # it bounds frame volume by wall-clock time instead of by answer rate.
    leaderboard_flush_ms: int = 150
    # Entries in a broadcast leaderboard frame. A participant outside this window still gets
    # their own rank attached (F5 AC-5).
    leaderboard_top_n: int = 20
    # Per-connection outbound queue. Full → drop the OLDEST frame: every frame is a full
    # snapshot, so the newest strictly supersedes the older (F7 AC-1).
    connection_queue_size: int = 100
    # Server-initiated keep-alive, to stop proxies reaping idle sockets.
    ws_ping_interval_seconds: float = 30.0
    # Token bucket per connection, so an answer flood costs the client and not the database.
    ws_rate_limit_per_second: float = 20.0
    ws_rate_limit_burst: int = 40
    ws_max_frame_bytes: int = 16 * 1024

    # ── Product defaults ────────────────────────────────────────────────────
    default_max_participants: int = 500
    max_display_name_length: int = 24

    # ── CORS ────────────────────────────────────────────────────────────────
    frontend_origin: str = "http://localhost:5173"

    @property
    def is_prod(self) -> bool:
        return self.env.lower() in {"production", "prod"}

    @property
    def redis_enabled(self) -> bool:
        return bool(self.redis_url.strip())

    @property
    def admin_enabled(self) -> bool:
        return bool(self.admin_password.strip())

    @property
    def generation_enabled(self) -> bool:
        return bool(self.gemini_api_key.strip())

    def key(self, *parts: str) -> str:
        """Namespaced Redis key, so one Redis can host several environments."""
        return ":".join((self.redis_key_prefix, *parts))


@lru_cache
def get_settings() -> Settings:
    return Settings()
