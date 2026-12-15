# 07 — Running and deploying

Local first, then GCP. Every command below is one that exists in this repo — nothing here is
aspirational.

---

## 1. Local development

### 1.1 Requirements

| Tool | Version | Why |
|---|---|---|
| Python | 3.12+ | The backend |
| [uv](https://docs.astral.sh/uv/) | 0.5+ | Dependency and venv management |
| Node | 22+ | The frontend |
| pnpm | 10+ | `corepack enable` provides it |
| Docker | any recent | Postgres + Redis |

### 1.2 Three commands

```bash
make up        # Postgres on :5433, Redis on :6380 (non-default ports, so nothing collides)
make setup     # install deps, run migrations, seed the demo quiz
make dev       # API on :8080, web on :5173
```

`make setup` prints a **host token**. It is shown once and never again — the server stores only
its SHA-256 hash ([`03`](03-data-model.md) §2.3). Keep it if you want to drive the demo session
from the host console; otherwise create a fresh session from `/host`, which mints a new one.

### 1.3 The demo

1. Open http://localhost:5173 and join with code `DEMO01`.
2. Open a second browser window (or a phone on the same network) and join with a different name.
3. Open http://localhost:5173/host in a third window, pick the quiz, and press **Start quiz**.
4. Answer on both learner windows and watch the leaderboard re-rank in the other one.

The third window is the interesting one: nothing on the learner screens polls. Every update
arrives over the socket.

### 1.4 Running with no infrastructure at all

Redis is optional. Clear it and the in-process leaderboard and event bus take over
([ADR-007](01-architecture.md#adr-007-every-external-dependency-has-an-in-process-implementation)):

```bash
REDIS_URL= make dev-api
```

The app is fully correct on a single instance that way — only cross-instance fan-out is lost.
`/health/ready` reports `degraded` rather than unready, deliberately
([`05`](05-realtime-and-scale.md) §5.4).

Postgres is **not** optional: it is the source of truth for scoring.

### 1.5 Tests

```bash
make test        # everything (122 tests)
make test-fast   # skip the slow concurrency tests
```

Postgres must be reachable. The suite creates and drops its own `quizrush_test` database on the
server `DATABASE_URL` points at (`backend/.env`); set `TEST_DATABASE_URL` to use another. With
`REDIS_URL` unset, the six Redis-specific tests skip and the remaining 116 still pass — see
[`08`](08-testing.md) §4.

### 1.6 Useful targets

| Command | Does |
|---|---|
| `make seed` | Recreate the demo quiz / session (idempotent) |
| `make lint` | ruff + tsc on both sides |
| `cd backend && make db-reset` | Drop, recreate, migrate, reseed |
| `cd backend && make verify-session SESSION=<uuid>` | Check the scoring invariant ([`06`](06-observability.md) §5) |
| `make down` / `make clean` | Stop containers / also drop volumes |

---

## 2. Configuration

All settings live in `backend/app/core/config.py` and come from the environment.
`backend/.env.example` is the annotated template.

| Variable | Default | Notes |
|---|---|---|
| `DATABASE_URL` | local :5433 | Driver prefix is normalised automatically — `postgresql://`, `+psycopg2` and `+asyncpg` all work |
| `REDIS_URL` | local :6380 | **Empty → in-process fallback** |
| `APP_SECRET` | `dev-secret-change-me` | Signs participant tokens. The app **refuses to boot** in production while this is the default |
| `LEADERBOARD_FLUSH_MS` | `150` | The main performance knob ([`05`](05-realtime-and-scale.md) §4.2) |
| `LEADERBOARD_TOP_N` | `20` | Entries per broadcast frame |
| `CONNECTION_QUEUE_SIZE` | `100` | Per-socket outbound queue before the oldest frame is shed |
| `WS_RATE_LIMIT_PER_SECOND` | `20` | Token bucket per connection |
| `FRONTEND_ORIGIN` | `http://localhost:5173` | CORS; comma-separated |
| `LOG_JSON` | `false` | `true` in production — Cloud Logging ingests it structured |

---

## 3. Deploying to GCP

Target topology, region `asia-southeast1`:

```mermaid
flowchart TB
    U["Browser"]
    FH["Firebase Hosting<br/>static SPA"]
    CR["Cloud Run<br/>quizrush-api"]
    SQL[("Cloud SQL<br/>Postgres 16")]
    MS[("Memorystore<br/>Redis 7")]
    SM["Secret Manager<br/>quizrush-env"]
    AR["Artifact Registry"]

    U -->|"HTML, JS"| FH
    FH -->|"rewrite: /api/**"| CR
    CR -->|"unix socket"| SQL
    CR -->|"VPC connector"| MS
    CR -->|"mounted as a file"| SM
    AR --> CR
```

**Why the Hosting rewrite.** `/api/**` is proxied to Cloud Run, so the browser sees **one
origin**. No CORS preflight, and — the part that actually matters — the WebSocket upgrade takes
the same path in production that it takes through the Vite dev proxy locally. There is no
environment in which the socket path is untested.

### 3.1 One-time setup

```bash
PROJECT=my-project ./scripts/setup-gcp.sh
```

Creates: the APIs, Artifact Registry, the `quizrush-run` service account (with least-privilege
roles), Cloud SQL, Memorystore, a Serverless VPC connector, and the `quizrush-env` secret. It is
safe to re-run — every step tolerates "already exists", so it doubles as a repair tool.

The database password and `APP_SECRET` are generated and written **only into the secret**. They
are not printed and not stored locally:

```bash
gcloud secrets versions access latest --secret=quizrush-env
```

### 3.2 One secret, not fifteen

The entire environment is a single Secret Manager secret, mounted as a file. The app reads it
via `ENV_FILE`. One thing to rotate, one thing to audit, and no drift between a `--set-env-vars`
list and what the code expects.

### 3.3 Deploy

```bash
./scripts/deploy-backend.sh     # build -> push -> migrate -> release -> smoke test
./scripts/deploy-frontend.sh    # build -> Firebase Hosting
./scripts/seed-remote.sh        # demo quiz in the deployed database
```

`deploy-backend.sh` finishes by hitting `/health` and `/health/ready`, and warns loudly if
readiness comes back `degraded` — that means Redis is unreachable, and a multi-instance deploy
would silently split participants into per-instance rooms.

### 3.4 Migrations run as a job, before the release

`cloudbuild.yaml` deploys and executes a Cloud Run **job** (`alembic upgrade head`) against the
new image, and only then updates the service. Running migrations at container startup would race
every cold start against every other one.

### 3.5 The Cloud Run flags that matter

| Flag | Value | Why |
|---|---|---|
| `--concurrency` | `250` | Connections are mostly-idle WebSockets — what asyncio is for. The default 80 would scale out on connection count rather than on load |
| `--timeout` | `3600` | The request timeout caps WebSocket lifetime; a quiz far outlasts the 60 s default |
| `--min-instances` | `1` | A cold start during a live quiz is visible to every participant |
| `--session-affinity` | on | Best-effort stickiness. **Not required for correctness** — a reconnect to any instance resumes ([`05`](05-realtime-and-scale.md) §5.2) — it just keeps a reconnecting client near a warm instance |
| `--vpc-connector` | `quizrush-connector` | Memorystore has no public IP; a connector is the only route |

### 3.6 Cost

Roughly, at demo scale: Cloud Run with `min-instances=1` ≈ $10–15/month, Cloud SQL `db-g1-small`
≈ $25, Memorystore 1 GB Basic ≈ $25, the VPC connector ≈ $8. Firebase Hosting is free at this
size.

To cut it: set `--min-instances 0` (accepting cold starts) and drop Memorystore entirely —
clearing `REDIS_URL` keeps a single instance fully correct. That takes it to roughly Cloud SQL
alone.

### 3.7 Rollback

Cloud Run keeps every revision:

```bash
gcloud run revisions list --service quizrush-api --region asia-southeast1
gcloud run services update-traffic quizrush-api --to-revisions REVISION=100 --region asia-southeast1
```

Migrations are forward-only in practice; every migration has a real `downgrade()`, but rolling
one back on a live database is a decision, not a script.

---

## 4. CI

Not included — the repo has no CI provider configured. The intended pipeline is small:

```yaml
# .github/workflows/ci.yml — sketch
# services: postgres:16, redis:7
# - uv sync && uv run ruff check . && uv run pytest
# - pnpm install && pnpm typecheck && pnpm build
```

Cloud Build deliberately does **not** run tests ([`cloudbuild.yaml`](../cloudbuild.yaml)): its
job is to ship a commit that CI has already verified, not to re-verify it.
