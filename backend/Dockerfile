# syntax=docker/dockerfile:1.7

# ── Stage 1: builder — resolve dependencies into a venv ──────────────────────
FROM python:3.12-slim-bookworm AS builder
ENV PIP_NO_CACHE_DIR=1 UV_LINK_MODE=copy UV_PROJECT_ENVIRONMENT=/opt/venv
WORKDIR /app

RUN pip install uv

# Lockfiles first, so the dependency layer caches unless they actually change. Copying the app
# before this would invalidate it on every source edit.
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project

COPY app ./app
COPY migrations ./migrations
COPY scripts ./scripts
COPY alembic.ini ./
RUN uv sync --frozen --no-dev

# ── Stage 2: runtime — only what we run ──────────────────────────────────────
FROM python:3.12-slim-bookworm AS runtime
ENV PATH="/opt/venv/bin:$PATH" \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PORT=8080
WORKDIR /app

# Non-root. Cloud Run does not require it, but a container that never needs root should not
# have it.
RUN useradd --uid 10001 --create-home --shell /usr/sbin/nologin appuser

COPY --from=builder /opt/venv /opt/venv
COPY --from=builder /app/app ./app
COPY --from=builder /app/migrations ./migrations
COPY --from=builder /app/scripts ./scripts
COPY --from=builder /app/alembic.ini ./alembic.ini

RUN find /opt/venv -type d -name __pycache__ -prune -exec rm -rf {} + 2>/dev/null || true \
 && chown -R appuser:appuser /app
USER appuser

EXPOSE 8080

# One uvicorn worker per container, scaled by instance count rather than by process count.
# Instances are interchangeable (docs/05 §2), so horizontal scaling is the axis that works —
# and multiple workers in one container would each hold their own hub with no shared memory,
# which buys nothing the bus does not already do.
CMD ["sh", "-c", "uvicorn app.main:app --host 0.0.0.0 --port ${PORT} --ws websockets --timeout-graceful-shutdown 10"]
