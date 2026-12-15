# 05 — Real-time, scalability, performance, reliability

> **"Build For the Future" deliverable.** How the real-time layer works, how it scales, where it
> is fast, how it fails, and what we traded away.

---

## 1. The realtime layer in one picture

```mermaid
flowchart LR
    subgraph proc["One API process"]
        WS1["socket: Alex"]
        WS2["socket: Sam"]
        WS3["socket: Kim"]
        HUB["Hub<br/>rooms: session_id to sockets<br/>dirty set + flush loop"]
        BUS["Bus<br/>publish / subscribe"]
    end
    RD[("Redis<br/>pub/sub + ZSET")]
    OTHER["Other API processes"]

    WS1 & WS2 & WS3 --- HUB
    HUB <--> BUS
    BUS <--> RD
    RD <--> OTHER
```

Three objects, each with one job:

| Object | Scope | Job |
|---|---|---|
| `Connection` | one socket | A bounded outbound queue and a writer task. Owns backpressure |
| `Hub` | one process | Which sockets are in which session. Owns coalescing |
| `Bus` | the cluster | Moves events between processes. Owns transport |

---

## 2. How it scales horizontally

**The scaling property we need: any participant can be on any instance.**

We get it by keeping the *process* free of session state. A process holds sockets and nothing
else. Everything a request needs is in Postgres (durable) or Redis (hot). So:

- Adding an instance adds connection capacity with no rebalancing and no handshake.
- Losing an instance drops its sockets; clients reconnect, land anywhere, and resume from the
  `joined` snapshot (§5.2). No state is lost because none was held.
- There is no "session owner" instance, no leader election, no consistent hashing, and no
  routing table. A participant does not need to reach a particular process.

```mermaid
flowchart TB
    LB["Load balancer"]
    I1["Instance 1<br/>sockets: A, B"]
    I2["Instance 2<br/>sockets: C"]
    I3["Instance 3<br/>sockets: D, E"]
    RD[("Redis")]

    LB --> I1 & I2 & I3
    I1 <-->|"pub/sub"| RD
    I2 <-->|"pub/sub"| RD
    I3 <-->|"pub/sub"| RD

    note["C answers on Instance 2.<br/>The event goes to Redis,<br/>lands on 1, 2 and 3,<br/>and reaches A, B, D, E."]
    I2 -.- note
```

**The one rule that makes this work** ([ADR-005](01-architecture.md#adr-005-the-bus-is-the-only-fan-out-path)):
publishing *always* goes through the bus, even when the publisher and the recipient are the same
process. The originating instance receives its own event back through the transport. One code
path for N=1 and N>1, so we cannot ship a fan-out bug that only manifests after a scale-up.

### 2.1 Where the ceiling actually is

| Resource | Limit | What raises it |
|---|---|---|
| Sockets per instance | ~10–15k (asyncio + file descriptors) | More instances |
| Redis pub/sub throughput | ~100k msg/s single node | Shard sessions across Redis nodes by `session_id` |
| Postgres writes | ~5k inserts/s on a modest instance | Batch answer inserts (§6.3); partition `answers` |
| **Fan-out frames** | **The real bottleneck** | Coalescing (§4.2) — already done |

Fan-out is the axis that bites first, because it is the one that grows as a *product* of two
numbers rather than a sum. §4.2 is how we bound it.

---

## 3. The leaderboard

### 3.1 Why a sorted set

The leaderboard is read on every tick and written on every answer. A Redis ZSET is the data
structure the problem is asking for:

| Operation | ZSET | `ORDER BY score DESC LIMIT 20` |
|---|---|---|
| Update one score | `ZADD`, O(log N) | `UPDATE` + index maintenance |
| Top 20 | `ZREVRANGE 0 19`, O(log N + 20) | Sort or index scan, on the write-hot table |
| One participant's rank | `ZREVRANK`, O(log N) | A window function over the whole session |

`ZREVRANK` is the one that settles it. "What rank am I?" for a participant in 47th place is a
single O(log N) call in Redis and a `RANK() OVER (...)` over every row in Postgres. We need it on
every broadcast, for every recipient outside the top N (F5 AC-5).

**We `ZADD` the committed total rather than `ZINCRBY`-ing a delta.** `ZINCRBY` is the reflex, but
the authoritative new total is already computed inside the answer transaction, so incrementing
separately in Redis would create a second copy that accumulates independently — and one lost or
duplicated increment would diverge from the truth permanently. Writing the committed total makes
divergence self-correcting: the next answer re-asserts the right number. Same O(log N), strictly
better failure behaviour.

### 3.2 Tie-breaking, encoded into the score

Two participants on 450 points need a stable, *fair* order. The rule (F5 AC-3): **whoever
reached the score first ranks higher.** Rewarding the earlier achievement is both intuitive and
stable — it does not flip on re-read.

We encode it into the ZSET member score so that ordering is a property of the data structure,
not of a post-processing step in the read path:

```
composite = points * 1e9  +  (1e9 - 1 - min(deciseconds_since_session_start, 1e9 - 1))
```

- The integer part orders by points.
- The fractional-rank part orders *ascending by time* within a points tier, because it is
  subtracted from a constant.
- IEEE-754 doubles carry 53 bits ≈ 9.0e15 of integer precision. At `1e9` per point, this is
  exact up to ~9,000,000 points — four orders of magnitude beyond any real session.
- Deciseconds (not milliseconds) keeps the time term inside 1e9 for sessions up to ~27 hours.

The decode is `points = floor(composite / 1e9)`, so a client never sees the composite. Unit
tests pin both the ordering and the round-trip (`test_leaderboard.py::test_tie_break_by_first_to_reach`,
`::test_composite_roundtrip`).

**Trade-off:** it is a clever encoding, and clever is a cost. We took it because the alternative
— fetching `last_scored_at` for every tied participant on every read — puts an unbounded query
on the hot path. The cleverness is confined to two functions, `encode_score` and `decode_score`,
both directly tested.

### 3.3 Redis is a cache, not a source of truth

Postgres holds `participants.score`. Redis mirrors it. The write order is **Postgres first,
Redis second**, which means Redis can only ever *lag*, never *lead*.

That ordering makes every failure mode benign:

| Failure | Result | Recovery |
|---|---|---|
| Postgres write fails | Nothing is scored, client gets an error and may retry | Client retry, idempotent |
| Postgres succeeds, Redis fails | Score is durable; leaderboard is briefly stale | Next rebuild, or the degraded read path |
| Redis is flushed entirely | Leaderboard is empty for one tick | `rebuild_from_db()` — one query, one `ZADD` pipeline |
| Redis is unreachable | In-process fan-out, Postgres-backed leaderboard | Reconnect loop restores it |

`rebuild_from_db()` runs lazily: a leaderboard read that finds an empty ZSET for a session with
participants rebuilds it. A cold instance therefore needs no warm-up protocol.

---

## 4. Performance

### 4.1 The hot path, measured in round trips

Submitting an answer:

1. Verify the participant token — **HMAC, no I/O**.
2. Load session + question — **process-local cache**, invalidated on lifecycle change. The
   question set for a live session is immutable, so this is a safe cache with an obvious
   invalidation trigger.
3. `INSERT INTO answers ... ` + `UPDATE participants ...` — **one transaction, one round trip.**
4. `ZINCRBY` + `PUBLISH` — **one Redis pipeline, one round trip.**

Two network round trips per answer. Steps 3 and 4 are where every millisecond lives, and both
are pipelined.

### 4.2 Coalescing: the one optimisation that matters

Naively, one answer → one broadcast. In a 200-person session where everyone answers inside 10
seconds, that is 200 × 200 = **40,000 frames**.

Instead, a score change marks the session **dirty**. A per-session flush loop wakes at most
every `LEADERBOARD_FLUSH_MS` (default 150) and, if dirty, renders the top-N **once** and sends
one frame per socket.

Same scenario, coalesced: 10 seconds ÷ 150 ms ≈ 67 ticks × 200 sockets = **13,400 frames**, and
the expensive part — the sort — happens 67 times instead of 200. More importantly the bound is
now `ticks × participants` rather than `answers × participants`: **frame volume no longer grows
with how fast people answer.**

```mermaid
sequenceDiagram
    participant A as Answers arriving
    participant H as Hub flush loop
    participant S as Sockets

    A->>H: score_changed, Alex
    A->>H: score_changed, Sam
    A->>H: score_changed, Kim
    Note over H: session marked dirty once
    H->>H: tick after 150 ms, render top-N once
    H->>S: one leaderboard frame per socket
```

The 150 ms figure is chosen against human perception: below roughly 200 ms, a UI update reads as
instantaneous. We spend that budget to cut frame volume by the ratio of answer rate to tick rate.

### 4.3 Rendering once, addressing many

Within a tick, the `entries` array is rendered **once** for the whole session. The per-recipient
part — `own`, present only for participants outside the top N — is attached per socket from an
already-computed rank map. One sort, N cheap attachments.

### 4.4 Other deliberate choices

- **Bounded queues, oldest-dropped.** Each connection has a 100-frame queue. Full → drop the
  oldest. Sound *because frames are snapshots*: the newest strictly supersedes the older. This
  is exactly why §4 of the contract specifies snapshots and not deltas.
- **No per-frame DB reads.** A broadcast reads Redis, never Postgres.
- **`orjson` for serialisation** — meaningfully faster than `json` on the frame path, which is
  the hottest loop in the process.
- **Connection pooling** with `pool_pre_ping`, and `statement_cache_size=0` so a transaction-mode
  pooler (PgBouncer, Cloud SQL proxy) does not choke on asyncpg prepared statements — a specific
  failure we have hit before in this stack and now configure against by default.

---

## 5. Reliability

### 5.1 Exactly-once scoring

Covered in [`03`](03-data-model.md) §2.5. The short version: `UNIQUE (participant_id,
question_id)`, an `ON CONFLICT DO NOTHING ... RETURNING` insert rather than check-then-insert,
and a duplicate replays the stored result. Under concurrent retries this yields one row and
identical responses (`test_scoring.py::test_concurrent_duplicate_submits`, which fires eight
parallel submissions and asserts exactly one wins).

### 5.2 Reconnect and resume

A dropped socket must not cost a participant their game.

```mermaid
sequenceDiagram
    participant C as Client
    participant A as Instance A
    participant B as Instance B

    C->>A: WS open, join with participant_token
    A-->>C: joined snapshot
    Note over C,A: network drops
    C->>C: exponential backoff, 0.5s 1s 2s 4s, capped at 10s, with jitter
    C->>B: WS open, join with the same participant_token
    B-->>C: joined snapshot, score and current question intact
```

What makes it work:
- The token carries `participant_id`, so identity survives the socket.
- `joined` is a **full snapshot**, so there is nothing to replay and no gap to reconcile — and
  it is the same code path as the first connect, which means the resume path is exercised by
  every single test that connects.
- The leaderboard `version` lets the client discard a stale frame that arrives after a newer one
  across the reconnect (F5 AC-4).
- Backoff is jittered so a mass disconnect (an instance dying) does not return as a
  synchronised thundering herd.

### 5.3 Error taxonomy

`AppError(code, http_status, message)` is the only exception the application raises
deliberately. One handler renders it to the REST envelope; another renders it to an `error`
frame. Unexpected exceptions become `internal_error` with a generic message and a `request_id`
— internals never reach a client.

Fatal vs. non-fatal on a socket is explicit: `unauthenticated` closes with `1008`; everything
else leaves the socket open, because closing a socket over a late answer would be a worse
experience than the late answer.

### 5.4 Graceful degradation

| Dependency | Down | Behaviour |
|---|---|---|
| Redis | Yes | Bus falls back to in-process; leaderboard reads from Postgres. Single-instance correct, multi-instance degraded to per-instance. `/health/ready` says `degraded`, **not** unready — evicting every instance because a *cache* is down converts a partial outage into a total one |
| Postgres | Yes | Scoring stops. `/health/ready` returns 503. Existing sockets stay open and keep receiving leaderboard frames from Redis |
| One instance | Dies | Its sockets reconnect elsewhere (§5.2) |

The Redis client reconnects with backoff in the background; recovery needs no restart.

### 5.5 Abuse and admission control

- **Per-connection frame rate limit** (default 20/s, token bucket): an `answer` flood is
  answered with `rate_limited` rather than with database load.
- **`max_participants`** per session, enforced at join.
- **Payload cap** (16 KB per frame) so a client cannot force a large allocation.
- **Name validation**: 1–24 chars, no control characters, uniqueness enforced by the database.

### 5.6 Shutdown

`SIGTERM` → stop accepting new connections → send `session_ended`-style close frames with code
`1001 (going away)` so clients reconnect *immediately* instead of waiting for a timeout → drain
in-flight work → close Redis and the engine. Cloud Run gives 10 s by default; the drain is
bounded well inside it.

---

## 6. Trade-offs we made, stated plainly

### 6.1 Things we chose not to build

| Not built | Why not | What it would cost to add |
|---|---|---|
| Durable event log (Kafka/Pub/Sub) | Leaderboard frames are snapshots with a 150 ms replacement rate. Durability buys nothing | Swap the transport in `providers/pubsub.py`; the bus interface does not change |
| Per-session sharding / sticky routing | Not needed — instances are interchangeable | Consistent hashing at the LB, plus a routing table to maintain |
| Client-side score prediction | Would show a number the server might disagree with. In a competitive context, being right beats being early | A reconciliation path, which is where this class of bug lives |
| Answer batching | Premature at this scale. Correct-first, then optimise | Buffer + flush in `answer_repo`; needs care not to weaken the uniqueness guarantee |
| Multi-region | One region, `asia-southeast1` — matching the rest of the stack | Cross-region Redis replication and a much harder consistency story |

### 6.2 Trade-offs we accepted

1. **Up to 150 ms of leaderboard staleness** for a large constant-factor cut in fan-out. Under
   the perceptual threshold; tunable by config if a product decision disagrees.
2. **At-most-once event delivery.** A dropped pub/sub message is repaired by the next tick.
   Correct *only* because frames are snapshots — noted here because it would become wrong the
   moment someone introduces a delta frame.
3. **Two systems on the write path** (Postgres then Redis). Ordered so Redis can only lag, and
   the lag self-heals.
4. **Answers are final.** Product rule, enforced by a constraint. Simplifies scoring enormously;
   costs the ability to change your mind.
5. **A clever composite score encoding.** Confined to two tested functions (§3.2).
6. **Connection state is process-local.** A crash drops sockets. Reconnect is cheap and
   correct, so we did not pay for connection migration.

### 6.3 What we would do first at 10x

1. **Shard Redis by `session_id`.** Pub/sub throughput is the first hard ceiling; sessions are a
   natural, already-isolated shard key.
2. **Batch answer inserts** in 10 ms windows. Fewer, larger transactions on the same rows —
   keeping the unique constraint intact via `ON CONFLICT DO NOTHING` with a `RETURNING` read-back.
3. **Move the flush loop to a dedicated broadcaster process** so socket-holding instances do
   nothing but write bytes to sockets.
4. **Partition `answers` by month** and move the analytics reads off the primary.
5. **Adaptive flush interval** — widen the tick automatically as a session grows, trading
   staleness for frame volume exactly when frame volume is what hurts.
