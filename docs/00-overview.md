# 00 — Overview

**QuizRush** is a real-time vocabulary quiz feature for an English-learning application.
Learners join a live quiz with a short code, answer timed questions, and watch a leaderboard
re-rank itself the instant anyone scores.

This repository is the response to the *Real-Time Vocabulary Quiz Coding Challenge*. We do
**Specs-Driven Development (SDD)**: the specs in `docs/` are written first and are normative;
the code in `backend/` and `frontend/` implements them.

---

## 1. Scope

### 1.1 The component we implemented

The challenge asks to **pick one core real-time component** and mock the rest. We implemented
the **real-time quiz server** — connections, scoring, and the leaderboard — because it holds
every hard problem in the challenge (consistency, fan-out, ordering, backpressure).

We also built a **real React client**, not a mock, because "the leaderboard updates promptly"
is a claim you have to *see* to believe, and a demo video needs something to show.

| Part | Status | Where |
|---|---|---|
| Real-time server: WS connections, scoring, leaderboard | **Built** | `backend/app/realtime`, `backend/app/services` |
| Durable state: quizzes, sessions, participants, answers | **Built** | `backend/app/models`, `backend/migrations` |
| React client: join → play → live leaderboard | **Built** | `frontend/src` |
| Host screen: presenter view, start / advance / end | **Built** | [`11`](11-host-and-player-roles.md) |
| Question authoring + AI generation | **Built** — admin console, LangGraph + Gemini | [`10`](10-admin-and-generation.md) |
| Simulated players (one-person live demo) | **Built** | `backend/app/services/simulation.py` |
| Learner accounts, billing, cross-session history | **Mocked** — a participant is a display name + a signed token; admin is one shared password | [`04`](04-api-contract.md) §6, [`10`](10-admin-and-generation.md) §2 |
| Content pipeline (where vocabulary items come from) | **Out of scope** | — |

### 1.2 What "mocked" means here

Mocked parts are *stubbed at a real boundary*, not faked inline. There is no user service, so
`ParticipantToken` is issued by the session service and verified like any other credential —
swapping in a real identity provider is a change to one module (`app/core/security.py`), not a
change to the protocol.

---

## 2. Acceptance criteria → where they are met

The challenge's three acceptance criteria, traced to the specs and code that satisfy them.

| # | Acceptance criterion | Spec | Implementation | Test |
|---|---|---|---|---|
| 1 | Users join a quiz session using a unique quiz ID | [`02`](02-features.md) F1 | `routers/sessions.py::join_session` | `test_session_flow.py::test_join_by_code` |
| 1b | Multiple users join the same session simultaneously | [`02`](02-features.md) F2 | `realtime/hub.py` room registry | `test_ws.py::test_many_participants_one_room` |
| 2 | Scores update in real time as answers are submitted | [`02`](02-features.md) F4 | `services/scoring.py` + `realtime/bus.py` | `test_scoring.py`, `test_ws.py::test_answer_updates_score` |
| 2b | The scoring system is accurate and consistent | [`02`](02-features.md) F4 §AC-3 | `UNIQUE(participant_id, question_id)` + server clock | `test_scoring.py::test_double_submit_is_idempotent` |
| 3 | A leaderboard displays current standings of all participants | [`02`](02-features.md) F5 | `services/leaderboard_service.py` | `test_leaderboard.py` |
| 3b | The leaderboard updates promptly as scores change | [`02`](02-features.md) F5 §AC-2 | coalesced broadcast, [`05`](05-realtime-and-scale.md) §4 | `test_ws.py::test_leaderboard_broadcast` |

And the four "Build For the Future" axes:

| Axis | Where it is argued | Where it is implemented |
|---|---|---|
| Scalability | [`05`](05-realtime-and-scale.md) §2, §6 | Redis pub/sub fan-out, stateless API instances |
| Performance | [`05`](05-realtime-and-scale.md) §4 | Redis ZSET leaderboard, coalesced broadcasts, bounded queues |
| Reliability | [`05`](05-realtime-and-scale.md) §5 | idempotent answers, reconnect-with-resume, graceful Redis degradation |
| Maintainability | [`01`](01-architecture.md) §5 | strict layering, repository pattern, one direction of dependency |
| Observability | [`06`](06-observability.md) | structured logs, Prometheus metrics, RED + per-stage latency |

---

## 3. Product rules that shape the design

These are decisions about the *product*, and they explain why the code looks the way it does.

1. **The server owns the clock.** Speed is part of the score, so the client's idea of "when I
   answered" is never trusted. Latency is measured from the server-stamped
   `question_started_at` to the server's receipt of the answer frame.
2. **An answer is final.** The first answer a participant submits for a question is the one
   that counts. A resend is not a correction — it is a duplicate, and duplicates are ignored
   (this is what makes a flaky mobile connection safe).
3. **A quiz is hosted, not self-serve.** Someone starts the session and advances the questions.
   This makes the real-time story honest: everyone is on the same question at the same time,
   which is what makes a shared leaderboard meaningful.
4. **Display names are per-session and unenforced globally.** Two people in different sessions
   may both be "Alex". Within one session, names are unique — the leaderboard has to be
   readable.
5. **Late joiners are welcome, not retconned.** You can join a running session; you simply have
   no score for the questions you missed. We never backfill.

---

## 4. Repository map

```
quiz-rush/
├── docs/              ← the specs (this tier). Start here.
├── backend/           ← FastAPI real-time server. See backend/README.md
│   ├── app/
│   │   ├── core/          config, errors, security, middleware, ids, metrics
│   │   ├── db/            engine + session lifecycle
│   │   ├── models/        SQLAlchemy ORM (one file per table)
│   │   ├── schemas/       Pydantic wire types (the API contract, in code)
│   │   ├── repositories/  all SQL lives here, nowhere else
│   │   ├── services/      business rules (scoring, sessions, leaderboard)
│   │   ├── realtime/      the WS hub, the event bus, the wire protocol
│   │   ├── providers/     external systems (Redis) behind interfaces
│   │   └── routers/       HTTP + WS endpoints, thin
│   ├── migrations/    Alembic, one table per file
│   └── tests/         pytest, every test named for the AC it proves
├── frontend/          ← React 19 client (Feature-Sliced Design)
│   ├── docs/          its OWN spec tier (FE 00–11) — UI concept, design system, flows
│   └── src/           pages / features / entities / shared / store
├── scripts/           ← local bootstrap + GCP deploy helpers
├── docker-compose.yml ← Postgres + Redis for local dev
└── cloudbuild.yaml    ← Cloud Run deploy
```

---

## 5. The docs

| Doc | What it answers |
|---|---|
| [`00-overview.md`](00-overview.md) | What is this, what is in scope, where is each AC met |
| [`01-architecture.md`](01-architecture.md) | **Part 1 deliverable** — diagram, components, data flow, technology justification |
| [`02-features.md`](02-features.md) | F1–F9 with acceptance criteria, each mapped to a named test |
| [`03-data-model.md`](03-data-model.md) | Tables, indexes, and the invariants the schema enforces |
| [`04-api-contract.md`](04-api-contract.md) | REST + WebSocket protocol — the FE/BE source of truth |
| [`05-realtime-and-scale.md`](05-realtime-and-scale.md) | **Build-for-the-future deliverable** — scalability, performance, reliability, trade-offs |
| [`06-observability.md`](06-observability.md) | Metrics, logs, traces, SLOs, and how to diagnose a bad session |
| [`07-deployment.md`](07-deployment.md) | Local dev, then GCP (Cloud Run, Memorystore, Cloud SQL) |
| [`08-testing.md`](08-testing.md) | Test strategy, the AC trace table, how to run it |
| [`09-ai-collaboration.md`](09-ai-collaboration.md) | **Required deliverable** — AI tools used, prompts, and the verification process |
| [`10-admin-and-generation.md`](10-admin-and-generation.md) | Admin console, LangGraph quiz generation, simulated players (F10–F12) |
| [`11-host-and-player-roles.md`](11-host-and-player-roles.md) | Host vs player, URL scheme, reload safety (F13) |

The client has its own spec tier, the same way the backend's specs live here:
**[`frontend/docs/`](../frontend/docs/00-overview.md)** (FE 00–11) — layering and ADR-F1…F8,
the design system, state homes, the socket client, per-screen specs, motion and accessibility,
wireframes, and what is verified.

---

## 6. Running it

Full instructions: [`07-deployment.md`](07-deployment.md) §1. The short version:

```bash
make up        # Postgres + Redis in Docker
make setup     # install deps, migrate, seed a demo quiz
make dev       # API on :8080, web on :5173
```

Open http://localhost:5173, join with code `DEMO01`, and open a second browser window to watch
the leaderboard move.
