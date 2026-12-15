# 01 — Architecture

> **Part 1 deliverable.** Architecture diagram, component descriptions, data flow, and the
> justification for every technology choice.

---

## 1. The shape of the problem

A real-time quiz is not a CRUD app with a WebSocket bolted on. Three properties drive the whole
design:

1. **Fan-out is asymmetric.** One answer from one participant produces a leaderboard update for
   *every* participant in the session. A 200-person session where everyone answers within 10
   seconds is 200 writes but 40,000 potential frames. The design must collapse that.
2. **Scoring must be exactly-once.** A score that increments twice because a phone retried on a
   flaky connection destroys the product's credibility. Idempotency is a schema-level
   guarantee, not a best-effort check.
3. **Connections are stateful, servers should not be.** WebSockets pin a user to one process,
   but we want to run N processes behind a load balancer and lose none of them when one dies.
   The fix is to make the *process* stateless with respect to *session* state: all durable
   state is in Postgres, all hot state in Redis, and the process holds nothing but sockets.

---

## 2. Architecture diagram

```mermaid
flowchart TB
    subgraph clients["Client tier"]
        LP["Learner PWA (React 19)"]
        HC["Host console"]
    end

    subgraph edge["Edge"]
        LB["Cloud Run ingress<br/>HTTP + WebSocket, sticky by connection"]
    end

    subgraph api["API tier — stateless, N instances"]
        direction TB
        R1["Instance 1<br/>FastAPI + uvicorn"]
        R2["Instance 2<br/>FastAPI + uvicorn"]
        RN["Instance N"]
    end

    subgraph inst["Inside one instance"]
        direction TB
        RT["Routers<br/>HTTP + WS, thin"]
        SVC["Services<br/>scoring, session, leaderboard"]
        REPO["Repositories<br/>all SQL"]
        HUB["Realtime hub<br/>room registry + coalescing broadcaster"]
        BUS["Event bus<br/>transport-agnostic"]
    end

    subgraph data["Data tier"]
        PG[("PostgreSQL<br/>durable source of truth")]
        RD[("Redis<br/>ZSET leaderboard + pub/sub")]
    end

    subgraph obs["Observability"]
        MET["Prometheus metrics<br/>/metrics"]
        LOG["Structured JSON logs<br/>Cloud Logging"]
    end

    LP -->|"REST join, then WS"| LB
    HC -->|"REST host controls"| LB
    LB --> R1 & R2 & RN

    R1 -.->|"is composed of"| inst
    RT --> SVC --> REPO --> PG
    SVC --> HUB
    HUB <--> BUS
    SVC -->|"ZINCRBY, ZREVRANGE"| RD
    BUS <-->|"PUBLISH / SUBSCRIBE"| RD

    R1 & R2 & RN --> MET
    R1 & R2 & RN --> LOG
```

**Read it in one sentence:** clients hold a WebSocket to *some* instance; an answer is scored
and persisted by that instance; the resulting leaderboard change is published to Redis, which
every instance receives, so every participant sees it regardless of which process holds their
socket.

---

## 3. Component descriptions

### 3.1 Client tier

| Component | Role |
|---|---|
| **Learner PWA** | React 19 + Vite. Joins over REST (to get a participant token), then holds one WebSocket for the whole session. Renders question, timer, instant answer feedback, and the live leaderboard. Owns *no* scoring logic — it displays what the server says. |
| **Host console** | Same app, different route. Calls REST endpoints to start the session, advance to the next question, and end it. Sees live participant count and the full standings. |

The client is deliberately dumb about rules and smart about presentation: the countdown is
cosmetic (the server decides when a question closes), and the leaderboard animates positions
using the server's ordering rather than sorting locally.

### 3.2 Edge

**Cloud Run ingress** terminates TLS and routes both HTTP and WebSocket upgrades. A WebSocket
is pinned to one instance for its lifetime — that is fine, because instances are
interchangeable. There is no sticky-session requirement across *reconnects*: a client that
reconnects to a different instance resumes correctly, because resume state lives in Postgres
and Redis, not in process memory ([`05`](05-realtime-and-scale.md) §5.2).

### 3.3 API tier — the layers inside one instance

Dependencies point **one way only**: `routers → services → repositories → database`. A router
never writes SQL; a repository never knows what a score means.

| Layer | Directory | Responsibility | Never does |
|---|---|---|---|
| **Routers** | `app/routers/` | Parse and validate input, call one service, shape the response. WS routers own the frame loop. | Business rules, SQL |
| **Services** | `app/services/` | The rules: how a score is computed, when a session may advance, what the leaderboard means. | Talk HTTP, write raw SQL |
| **Repositories** | `app/repositories/` | Every SQL statement in the system, plus the Redis leaderboard ops. | Make decisions |
| **Realtime** | `app/realtime/` | `hub.py` — the room registry (which sockets are in which session) and the coalescing broadcaster. `bus.py` — publish/subscribe across instances. `protocol.py` — the frame types. | Touch the DB |
| **Providers** | `app/providers/` | External systems behind an interface: `redis.py`, `pubsub.py`. Each has an in-process implementation so the app runs with zero infrastructure. | Leak vendor types upward |
| **Core** | `app/core/` | Config, error taxonomy, request-ID middleware, token signing, UUIDv7, metrics registry. | Contain features |

The two realtime pieces are worth separating in your head:

- **The hub is local.** It knows the sockets *this process* holds, keyed by session. It is a
  `dict[session_id, set[Connection]]` plus a flush loop.
- **The bus is global.** It carries events between processes. The hub subscribes to the bus and
  delivers to its local sockets.

Crucially, **publishing always goes through the bus**, even for an event that only concerns
sockets on the same instance. The originating instance receives its own event back through the
transport. One code path serves both the single-process and the multi-process case, so we never
ship a bug that only appears at N > 1 — a pattern carried over from prior work
([ADR-005](#adr-005-the-bus-is-the-only-fan-out-path)).

### 3.4 Data tier

| Store | Holds | Why this store |
|---|---|---|
| **PostgreSQL** | Quizzes, questions, sessions, participants, answers, final scores | It is the durable, auditable truth. The `UNIQUE(participant_id, question_id)` constraint on `answers` is what makes scoring exactly-once — a guarantee we want enforced by the database, not by application code that can race. |
| **Redis** | `ZSET` leaderboard per session, pub/sub channel for cross-instance events, question-window keys | A sorted set gives O(log N) score update and O(log N + M) top-M read. Pub/sub gives us fan-out without every instance polling Postgres. Both are *derived* — Redis can be flushed and rebuilt from Postgres at any time ([`05`](05-realtime-and-scale.md) §3.3). |

**Redis is a cache and a bus, never a source of truth.** If Redis disappears, scoring still
works: the leaderboard falls back to a Postgres aggregate query and fan-out falls back to
in-process delivery. The session degrades (cross-instance updates stop) but does not corrupt.

---

## 4. Data flow

### 4.1 Join → answer → leaderboard

```mermaid
sequenceDiagram
    autonumber
    participant C as Learner client
    participant API as API instance A
    participant PG as PostgreSQL
    participant RD as Redis
    participant B as API instance B
    participant O as Other learners on B

    Note over C,API: Phase 1 — join over REST
    C->>API: POST /sessions/join with join_code and display_name
    API->>PG: find session by code, insert participant
    PG-->>API: participant row
    API-->>C: participant_token, session snapshot, leaderboard snapshot

    Note over C,API: Phase 2 — open the stream
    C->>API: WS connect to /sessions/stream
    C->>API: frame type join, carrying participant_token
    API->>API: verify token, register socket in the local hub room
    API-->>C: frame type joined, with current question and standings
    API->>RD: PUBLISH participant_joined
    RD-->>B: participant_joined
    B-->>O: frame type participant_joined

    Note over C,RD: Phase 3 — answer and score
    C->>API: frame type answer, with question_id and choice_index
    API->>PG: INSERT answer, unique on participant and question
    alt first submission
        PG-->>API: inserted, points computed server-side
        API->>RD: ZINCRBY leaderboard by points
        API->>RD: PUBLISH score_changed
    else duplicate submission
        PG-->>API: conflict, no row written
        API-->>C: frame type answer_result, replaying the stored result
    end
    API-->>C: frame type answer_result, with correct flag and total

    Note over RD,O: Phase 4 — fan out the new standings
    RD-->>API: score_changed
    RD-->>B: score_changed
    API->>API: mark session dirty, coalesce for 150 ms
    B->>B: mark session dirty, coalesce for 150 ms
    API->>RD: ZREVRANGE top 20
    B->>RD: ZREVRANGE top 20
    API-->>C: frame type leaderboard
    B-->>O: frame type leaderboard
```

Walking the numbered steps in prose, because the challenge asks for the data flow explicitly:

1. **Join (REST, not WS).** The client posts a join code and a display name. The server resolves
   the code to a session, creates (or re-attaches to) a participant row, and returns a signed
   `participant_token` plus a full snapshot. We join over REST rather than in the socket so
   that failures — wrong code, name taken, session closed — arrive as ordinary HTTP errors with
   ordinary status codes, instead of as a socket that closes for an unclear reason.
2. **Connect.** The client opens the WebSocket and sends a `join` frame carrying the token.
   Auth rides in the first frame, never in the query string, because URLs get written to access
   logs. The instance verifies the token and registers the socket in its local room.
3. **Answer.** The client sends `{type: "answer", question_id, choice_index}`. The server —
   never the client — decides correctness, measures elapsed time against the server-stamped
   question start, computes points, and writes the answer row. The unique constraint makes the
   second attempt a no-op that returns the *original* result.
4. **Score.** On a successful insert, the participant's total is incremented in the Redis ZSET
   and a `score_changed` event is published.
5. **Fan out.** Every instance receives the event and marks that session dirty. A per-session
   flush loop wakes at most every 150 ms, reads the top slice once, and sends one `leaderboard`
   frame per socket. Twenty answers landing in the same 150 ms window produce **one** broadcast,
   not twenty ([`05`](05-realtime-and-scale.md) §4.2).

### 4.2 Host advances a question

```mermaid
sequenceDiagram
    autonumber
    participant H as Host console
    participant API as API instance
    participant PG as PostgreSQL
    participant RD as Redis
    participant L as All learners

    H->>API: POST /sessions/id/next with host_token
    API->>PG: advance current_question_index, stamp question_started_at
    PG-->>API: updated session
    API->>RD: PUBLISH question_started, carrying the server start time
    RD-->>API: question_started
    API-->>L: frame type question_started, with prompt, choices, deadline
    Note over L: the client countdown is cosmetic, the server owns the deadline
```

The prompt and choices go out over the socket, but the **correct answer never does**. It stays
server-side until the question closes. A client that inspects its own WebSocket traffic learns
nothing.

---

## 5. Technologies and tools — and why

Every choice below is justified against the alternative we rejected.

### Backend: Python 3.12 + FastAPI + uvicorn

- **Why:** FastAPI treats WebSockets as a first-class route type, so HTTP and WS share one
  dependency-injection system, one error taxonomy, and one deployment artifact. Pydantic v2
  validates the wire protocol at the boundary, which for a frame-based protocol is most of the
  parsing work done for free.
- **Why async specifically:** a quiz server is I/O-bound and connection-heavy — thousands of
  mostly-idle sockets. That is the workload asyncio is for. A thread-per-connection model would
  cost ~8 MB of stack per idle learner.
- **Rejected:** Node.js + Socket.IO is the conventional pick and would work well. We chose
  Python for team consistency with the existing services in this stack, and because typed
  Pydantic schemas plus SQLAlchemy 2.0 give a stronger correctness story for the *scoring* half
  of the problem, which is the half that must not be wrong.

### Real-time transport: raw WebSocket, JSON frames

- **Why:** the protocol is small (9 server frames, 3 client frames) and fully specified in
  [`04-api-contract.md`](04-api-contract.md). A raw socket keeps the client dependency-free and
  the frames inspectable in browser devtools, which matters for a demo.
- **Rejected:** *Socket.IO* — brings a broker adapter and reconnection for free, but pins us to
  its client library and its framing. *Server-Sent Events* — one-directional, so answers would
  need a second channel; that split makes ordering harder to reason about. *WebTransport* —
  not yet universally available.
- **Trade-off accepted:** we implement our own reconnect-with-resume. It is ~40 lines on the
  client and is specified in [`05`](05-realtime-and-scale.md) §5.2.

### Durable state: PostgreSQL 16 + SQLAlchemy 2.0 async + Alembic

- **Why:** the scoring guarantee is a uniqueness constraint, and relational databases are the
  tool that enforces those under concurrency. We also get transactional writes across
  `answers` and `participants`, so a score can never be credited without its answer.
- **Why SQLAlchemy 2.0:** typed `select()` constructs and a real async engine. The repository
  layer keeps every statement in one place, which is what makes the tier boundary auditable.
- **Why Alembic, one table per migration file:** small, reviewable, reversible migrations. A
  convention carried from prior projects that has repeatedly paid for itself.

### Hot state and fan-out: Redis 7

- **Why a ZSET for the leaderboard:** it is the exact data structure for the problem. `ZINCRBY`
  is O(log N) and `ZREVRANGE 0 19` is O(log N + 20) regardless of session size. The alternative
  — `ORDER BY score DESC LIMIT 20` on every answer — is a sort per broadcast and puts the
  read-hot path on the write-hot database.
- **Why Redis pub/sub for events:** at-most-once delivery is *correct* for this payload. A
  leaderboard frame is a full snapshot, not a delta, so a dropped message is repaired by the
  next one, ~150 ms later. Paying for a durable broker would buy a guarantee we do not need.
- **Rejected:** *Kafka / Pub/Sub* — durable, ordered, and far too heavy for ephemeral frames;
  the operational cost is real and the benefit is zero here. *Postgres `LISTEN/NOTIFY`* —
  appealing (one fewer system) but ties fan-out to a connection-limited resource we would rather
  keep for queries.
- **Scored composite:** ties are broken by *who got there first*, encoded into the ZSET score
  itself so ordering is a property of the data structure and not of the read path
  ([`05`](05-realtime-and-scale.md) §3.2).

### Frontend: React 19 + Vite + TypeScript + Tailwind v4

- **Why:** Vite's dev server makes the two-window demo loop instant. Tailwind v4's CSS-first
  config keeps the whole theme in one file. React 19's concurrent rendering keeps the
  leaderboard smooth while frames arrive.
- **Supporting picks:** **TanStack Query** for REST (cache + retry, no hand-written loading
  state); **Zustand** for the socket-fed live state, which is push-based and does not belong in
  a request cache; **Motion** for the leaderboard's layout animation — a row that *slides* from
  4th to 2nd communicates "you just passed someone" better than any number.
- **Architecture:** Feature-Sliced Design (`pages / features / entities / shared`, plus `store`) — the
  same structure as the other frontends in this stack, so the layering argument is identical on
  both sides of the wire.

### Local development: Docker Compose

- **Why:** `make up` gives Postgres and Redis with pinned versions and no global installs. The
  app also runs with **neither** — config flags swap Redis for in-process implementations — so
  a reviewer with nothing but Python can still run the tests.

### Deployment: Cloud Run + Artifact Registry + Secret Manager, `asia-southeast1`

- **Why Cloud Run:** it supports WebSockets, scales to zero between demos, and scales out by
  instance count — which is exactly the axis our design scales on, since instances are
  interchangeable. Region matches the existing footprint.
- **Managed dependencies:** Cloud SQL (Postgres) and Memorystore (Redis). Both are swappable —
  the app only needs a `DATABASE_URL` and a `REDIS_URL`.
- See [`07-deployment.md`](07-deployment.md) for the scripts and the exact `gcloud` invocations.

---

## 6. Architecture decision records

#### ADR-001: Join over REST, stream over WebSocket
**Decision.** Joining is `POST /sessions/join`; the socket is opened afterwards with the token it
returns.
**Why.** Join has four distinct failure modes (unknown code, closed session, duplicate name,
session full). HTTP status codes express those; a socket close code does not. It also keeps the
socket's frame loop free of enrolment logic.
**Cost.** One extra round trip before the stream opens. Irrelevant at human timescales.

#### ADR-002: The server owns the clock
**Decision.** `question_started_at` is stamped by the server and the speed bonus is measured from
it. Client timestamps are ignored entirely.
**Why.** Speed affects score, so a client-supplied time is a cheat vector. The client countdown
is cosmetic.
**Cost.** A participant on a slow network is scored slightly worse. Accepted: the alternative is
unauditable.

#### ADR-003: Exactly-once scoring is a database constraint
**Decision.** `UNIQUE(participant_id, question_id)` on `answers`. A duplicate submit is caught as
an integrity error and answered with the *stored* result.
**Why.** Application-level "check then insert" races under concurrency. The database does not.
**Cost.** A participant genuinely cannot change their answer. That is the product rule
([`00`](00-overview.md) §3.2), so the constraint and the rule agree.

#### ADR-004: Redis is derived state, never the source of truth
**Decision.** Postgres holds scores. Redis holds a ZSET that mirrors them and can be rebuilt with
one query.
**Why.** It makes Redis loss an availability event, not a data-loss event, and it means a cold
instance needs no warm-up handshake.
**Cost.** A score write touches two systems. Ordering is Postgres-first, so Redis can only ever
lag, never lead — and lag self-heals on the next rebuild.

#### ADR-005: The bus is the only fan-out path
**Decision.** Even same-instance delivery is published to the bus and received back through the
transport. There is no local shortcut.
**Why.** One code path for N=1 and N>1. Bugs that only appear under horizontal scale are the
expensive kind, and this eliminates the class.
**Cost.** A local event makes a Redis round trip (sub-millisecond in-region). Worth it.

#### ADR-006: Broadcasts are coalesced, not per-event
**Decision.** A score change marks the session dirty; a per-session loop flushes at most every
`LEADERBOARD_FLUSH_MS` (default 150).
**Why.** Fan-out is the scaling bottleneck. Coalescing turns O(answers x participants) frames into
O(ticks x participants), which is bounded by wall-clock time rather than by crowd size.
**Cost.** Up to 150 ms of staleness — well under the ~200 ms threshold where a UI update stops
feeling instantaneous.

#### ADR-007: Every external dependency has an in-process implementation
**Decision.** `providers/pubsub.py` and `providers/redis.py` each ship a real implementation and an
in-memory one, chosen by config.
**Why.** Tests run with no Docker. A reviewer can run the server with nothing installed. And it
forces the interface to stay narrow enough to be swappable.
**Cost.** Two implementations to keep honest — mitigated by running the same test suite against
both ([`08`](08-testing.md) §4).
