<div align="center">

# ⚡ QuizRush

**A real-time vocabulary quiz for an English-learning app.**
Join with a code, answer against the clock, watch the leaderboard re-rank live.

*Built as the response to a real-time quiz coding challenge.*

</div>

---

## Run it in three commands

```bash
make up        # Postgres + Redis in Docker (ports 5433 / 6380 — nothing collides)
make setup     # install deps, migrate, seed a demo quiz
make dev       # API on :8080, web on :5173
```

Open http://localhost:5173 and join with code **`DEMO01`**.

**The one-person demo** — no second browser window needed. Go to
http://localhost:5173/admin (after setting `ADMIN_PASSWORD` in `backend/.env` to a value you
generated; empty keeps the admin API off):

1. **Generate** a quiz with AI, or use the seeded one.
2. **Launch** it — you get a join code.
3. Expand the session and **Add players**: simulated learners join and answer on their own.
4. Join yourself with the code in another tab, then **Start**.

The leaderboard re-ranks live around you. The bots are real participants scoring through the
real path — if they climb the board, the board works.

```bash
make test      # 175 tests. Redis optional; no Gemini key needed
```

---

## What was built

The challenge asks for **one core real-time component**, with the rest mocked. I implemented the
**real-time quiz server** — connections, scoring and the leaderboard — because it holds every
hard problem in the brief. I also built a real React client, because "the leaderboard updates
promptly" is a claim you have to see.

| | |
|---|---|
| **Built** | WebSocket server, exactly-once scoring, Redis-backed live leaderboard, host-controlled lifecycle, reconnect-with-resume, backpressure handling, Prometheus metrics, React client + host console |
| **Also built** | Authenticated **admin console**: quiz management, **AI quiz generation** (LangGraph + Gemini), and **simulated players** so one person can demo a live leaderboard — [`docs/10`](docs/10-admin-and-generation.md) |
| **Mocked** | Participants are a display name + a signed token; admin is one shared password (no user accounts) |
| **Out of scope** | Content pipeline, payments, cross-session learner history |

---

## The three acceptance criteria

| Criterion | Where | Proven by |
|---|---|---|
| Join a session with a unique quiz ID | `routers/sessions.py` | `test_session_flow.py` (9 tests) |
| Scores update in real time, accurately and consistently | `services/scoring.py` + `UNIQUE(participant_id, question_id)` | `test_scoring.py` (13 tests, incl. 8 parallel duplicate submits) |
| Leaderboard shows live standings and updates promptly | `services/leaderboard_service.py` + `realtime/hub.py` | `test_leaderboard.py`, `test_ws.py::test_leaderboard_broadcast` |

---

## How it works

```mermaid
flowchart LR
    C["Learner client"] -->|"1 - REST join"| API
    C -->|"2 - WebSocket"| API["API instance<br/>(stateless, N of them)"]
    API -->|"3 - insert answer + score,<br/>one transaction"| PG[("PostgreSQL")]
    API -->|"4 - mirror total, publish"| RD[("Redis<br/>ZSET + pub/sub")]
    RD -->|"5 - every instance"| OTHER["Other instances"]
    OTHER -->|"6 - coalesced broadcast"| C2["Everyone else"]
```

Three ideas carry the design:

**1. Exactly-once scoring is a database constraint, not application logic.**
`UNIQUE (participant_id, question_id)` plus an `ON CONFLICT DO NOTHING` insert. A retry from a
flaky phone returns the *original* result instead of scoring twice. Check-then-insert races;
this does not.

**2. Fan-out is coalesced, so frame volume is bounded by time, not by crowd size.**
A score change marks a session dirty; a loop flushes at most every 150 ms. Twenty answers in one
window produce **one** broadcast. Naively, a 200-person session is 40,000 frames — the axis that
breaks first, bounded before it can.

**3. Processes are stateless; Redis is a cache, never the truth.**
An instance holds sockets and nothing else, so any participant can be on any instance and a
reconnect lands anywhere. Postgres holds scores; Redis mirrors them and rebuilds from one query.
Lose Redis and the leaderboard degrades to Postgres rather than breaking.

Full reasoning, trade-offs and the "what we'd do at 10x" list:
**[`docs/05-realtime-and-scale.md`](docs/05-realtime-and-scale.md)**.

---

## Documentation

Specs-Driven Development: the docs are normative, the code implements them.

| | |
|---|---|
| [`00-overview.md`](docs/00-overview.md) | Scope, and where every acceptance criterion is met |
| [`01-architecture.md`](docs/01-architecture.md) | **Part 1 deliverable** — diagrams, components, data flow, technology justification, 7 ADRs |
| [`02-features.md`](docs/02-features.md) | F1–F9, every AC mapped to a named test (F10–F12 live in `10`) |
| [`03-data-model.md`](docs/03-data-model.md) | Schema, indexes, invariants |
| [`04-api-contract.md`](docs/04-api-contract.md) | REST + WebSocket protocol — the FE/BE source of truth |
| [`05-realtime-and-scale.md`](docs/05-realtime-and-scale.md) | **Scalability, performance, reliability, trade-offs** |
| [`06-observability.md`](docs/06-observability.md) | Metrics, logs, SLOs, how to diagnose a frozen leaderboard |
| [`07-deployment.md`](docs/07-deployment.md) | Local dev, then GCP |
| [`08-testing.md`](docs/08-testing.md) | Strategy and the AC trace table |
| [`09-ai-collaboration.md`](docs/09-ai-collaboration.md) | **Required deliverable** — tools, prompts, and the bugs verification caught |
| [`10-admin-and-generation.md`](docs/10-admin-and-generation.md) | Admin console, LangGraph quiz generation, simulated players |
| [`11-host-and-player-roles.md`](docs/11-host-and-player-roles.md) | Host vs player roles, URL scheme, reload safety |

The client is spec'd in its own tier — **[`frontend/docs/`](frontend/docs/00-overview.md)**
(FE 00–11): layering + ADR-F1…F8, design system, state homes, socket client, per-screen
specs, motion and accessibility, wireframes, testing.

---

## Stack

**Backend** — Python 3.12, FastAPI, SQLAlchemy 2.0 (async), Alembic, PostgreSQL 16, Redis 7,
LangGraph + Gemini (quiz generation), Prometheus.
**Frontend** — React 19, TypeScript, Vite, Tailwind v4, TanStack Query, Zustand, Motion.
**Infra** — Docker Compose locally; Cloud Run + Cloud SQL + Memorystore + Firebase Hosting on GCP.

Every choice is justified against the alternative it beat in
[`docs/01`](docs/01-architecture.md) §5.

---

## Layout

```
quiz-rush/
├── docs/                    the specs — start at docs/00-overview.md
├── backend/
│   ├── app/
│   │   ├── core/            config, errors, security, metrics, middleware
│   │   ├── models/          one file per table
│   │   ├── repositories/    all SQL lives here, nowhere else
│   │   ├── services/        the business rules
│   │   ├── realtime/        hub (rooms + coalescing), bus (cross-instance), protocol
│   │   ├── providers/       Redis + pub/sub, each with an in-process implementation
│   │   └── routers/         HTTP + WS endpoints, thin
│   ├── migrations/          one table per file
│   └── tests/               175 tests, each named for the AC it proves
├── frontend/src/
│   ├── pages/               route-level screens (join, play, host, admin)
│   ├── features/            play loop, animated leaderboard, admin panels
│   ├── entities/session/    wire types, mirroring docs/04
│   ├── shared/              REST client, the WebSocket with reconnect, UI primitives
│   └── store/               Zustand — socket-pushed live state
├── scripts/                 GCP setup + deploy
└── docker-compose.yml
```

Dependencies point one way: `routers → services → repositories → database`. A router never
writes SQL; a repository never decides anything.

---

## Deploying

```bash
PROJECT=my-project ./scripts/setup-gcp.sh   # one-time: APIs, SQL, Redis, secret, IAM
./scripts/deploy-backend.sh                 # build → migrate → release → smoke test
./scripts/deploy-frontend.sh                # build → Firebase Hosting
```

Details and the reasoning behind each Cloud Run flag: [`docs/07`](docs/07-deployment.md) §3.

---

## License

[MIT](LICENSE).
