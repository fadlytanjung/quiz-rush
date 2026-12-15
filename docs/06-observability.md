# 06 — Monitoring and observability

> The challenge asks: *how would you monitor this component and diagnose issues?* This is that
> answer, and the parts marked **Built** are implemented.

The guiding principle: **a real-time system fails in ways a request-count graph cannot see.**
Every HTTP request can be a 200 while every participant's leaderboard is frozen. So we
instrument the *streaming* path — connections, fan-out lag, queue depth — not just the request
path.

---

## 1. The three questions

Instrumentation is designed backwards from the questions we would actually ask at 2 a.m.

| Question | The signal that answers it |
|---|---|
| "Is the quiz working right now?" | `quiz_active_sessions`, `quiz_connections_open`, broadcast-lag p99 |
| "Why is the leaderboard slow for one session?" | Per-session dirty-to-flush latency, queue depth, dropped frames |
| "Did anyone get scored wrong?" | Scoring-error counter, duplicate-submit counter, invariant check (§5) |

---

## 2. Metrics — **Built**

Prometheus exposition at `GET /metrics` (`app/core/metrics.py`). Names follow the
`quiz_<subject>_<unit>` convention.

### 2.1 RED metrics for the request path

| Metric | Type | Labels | Why |
|---|---|---|---|
| `quiz_http_requests_total` | counter | `method`, `route`, `status` | Rate + errors |
| `quiz_http_request_duration_seconds` | histogram | `method`, `route` | Duration. Buckets: 5 ms → 5 s |

### 2.2 The realtime path — where the real signal is

| Metric | Type | Labels | Why |
|---|---|---|---|
| `quiz_connections_open` | gauge | — | Live sockets. Sudden drop = an instance died or a proxy is reaping |
| `quiz_connections_total` | counter | `outcome` (`accepted`/`rejected_auth`/`rejected_full`) | Churn, and whether auth is failing |
| `quiz_active_sessions` | gauge | — | Rooms with ≥1 socket |
| `quiz_frames_sent_total` | counter | `frame_type` | Fan-out volume by kind |
| `quiz_frames_dropped_total` | counter | `reason` (`queue_full`/`closed`) | **The backpressure alarm.** Non-zero = clients are being outpaced |
| `quiz_send_queue_depth` | histogram | — | Sampled per flush. Rising p99 precedes drops |
| `quiz_broadcast_lag_seconds` | histogram | — | **The key SLI**: dirty-marked → frame written to socket |
| `quiz_broadcast_fanout_size` | histogram | — | Sockets per broadcast; how coalescing is actually paying off |

### 2.3 Domain metrics — the ones that catch *wrong*, not just *slow*

| Metric | Type | Labels | Why |
|---|---|---|---|
| `quiz_answers_total` | counter | `outcome` (`scored`/`duplicate`/`late`/`rejected`) | A `duplicate` spike means clients are retrying — i.e. the socket is flaky |
| `quiz_scoring_duration_seconds` | histogram | — | Answer received → committed |
| `quiz_leaderboard_reads_total` | counter | `source` (`redis`/`postgres`) | **Any `postgres` here means Redis is degraded.** Best single "are we in fallback?" signal |
| `quiz_leaderboard_rebuilds_total` | counter | — | Cache loss rate |
| `quiz_sessions_started_total` / `_ended_total` | counter | — | Product usage |
| `quiz_participants_joined_total` | counter | — | |

### 2.4 Dependencies

| Metric | Type | Labels |
|---|---|---|
| `quiz_redis_operations_total` | counter | `op`, `outcome` |
| `quiz_redis_operation_duration_seconds` | histogram | `op` |
| `quiz_db_operation_duration_seconds` | histogram | `op` |
| `quiz_bus_events_total` | counter | `event_type`, `direction` (`published`/`received`) |

**Published vs. received is the multi-instance health check.** In a healthy N-instance cluster,
`received ≈ published × N`. A ratio that drifts means an instance has silently lost its
subscription — a failure mode that is otherwise completely invisible, because that instance's
own traffic still looks fine.

---

## 3. Logging — **Built**

Structured JSON to stdout (`app/core/logging.py`), which Cloud Logging ingests as structured
fields with no agent.

```json
{
  "timestamp": "2026-09-19T04:21:00.130Z",
  "severity": "INFO",
  "message": "answer scored",
  "request_id": "01996f2a-....",
  "session_id": "0199....",
  "participant_id": "0199....",
  "question_index": 3,
  "points_awarded": 137,
  "elapsed_ms": 5240,
  "duration_ms": 4.1
}
```

Rules:
1. **`request_id` on every line** (F8 AC-2). From `X-Request-ID` or generated; carried through a
   `contextvar` so no function has to thread it manually. Returned on every response, so a user
   report of "it broke" becomes one log query.
2. **`session_id` on every realtime line.** The natural unit of a support request is one quiz.
3. **Log decisions, not data.** "answer scored" with its inputs — not a frame dump.
4. **No secrets, ever.** Tokens are never logged, not even truncated.
5. **Sampling.** `question_started` and lifecycle events are always logged; per-frame sends are
   sampled at 1% to keep a 500-person session from producing 500 lines per tick.

**Severity mapping:** `AppError` with a 4xx → `INFO` (a client did something wrong; that is not
our incident). 5xx and unexpected exceptions → `ERROR` with a stack trace. Degradation events
(Redis fallback engaged) → `WARNING`.

---

## 4. Tracing — *designed, not built*

OpenTelemetry auto-instrumentation for FastAPI, SQLAlchemy, and redis-py would cover the REST
path for free. The part worth a hand-written span is the one auto-instrumentation cannot see:

```
span: answer.submit            (participant_id, session_id, question_index)
 ├─ span: answer.persist       (db)
 ├─ span: leaderboard.increment (redis)
 └─ span: bus.publish          (redis)
        ╎ trace context carried in the event payload
        ╎
        └─ span: hub.broadcast  (on every receiving instance)
             └─ span: socket.send  (fanout_size)
```

Propagating the trace context **through the pub/sub payload** is the piece that matters: it
stitches "Alex answered on instance 2" to "Kim's socket on instance 3 got the frame 180 ms
later" into one trace. Without it, cross-instance lag is unattributable.

Not built because it needs a collector to be worth anything, and the metrics above answer the
operational questions at this scale. The hook is a two-line addition to `bus.publish`.

---

## 5. Correctness monitoring

Speed problems show up in latency graphs. *Wrongness* does not — which is why the scoring
invariant gets its own check.

**The invariant** ([`03`](03-data-model.md) §3.1): `participants.score` must equal the sum of
that participant's `answers.points_awarded`.

```sql
SELECT p.id, p.score, COALESCE(SUM(a.points_awarded), 0) AS computed
FROM participants p
LEFT JOIN answers a ON a.participant_id = p.id
WHERE p.session_id = :session_id
GROUP BY p.id, p.score
HAVING p.score <> COALESCE(SUM(a.points_awarded), 0);
```

Zero rows is the only acceptable result. It runs in two places: asserted at the end of every
session-flow test (`test_scoring.py::test_total_equals_sum_of_awards`), and available as
`make verify-session SESSION=<id>` for production spot-checks. As a scheduled job it would
export `quiz_score_drift_total`, and any non-zero value is a page — it means a scoring bug is
live and users are being told the wrong thing.

---

## 6. SLOs and alerts

| SLI | SLO | Alert |
|---|---|---|
| Broadcast lag p99 (`quiz_broadcast_lag_seconds`) | < 500 ms | p99 > 1 s for 2 min → page |
| Answer scoring p99 | < 200 ms | p99 > 1 s for 5 min → ticket |
| Frames dropped (`quiz_frames_dropped_total`) | ~0 | Any sustained rate > 1/s → ticket |
| Join success rate | > 99.5% | < 99% over 5 min → page |
| Leaderboard source = postgres | 0 | Any occurrence → ticket (Redis is degraded) |
| Score drift | 0 | Any occurrence → **page** |
| `/health/ready` | 200 | 3 consecutive failures → page |

Paging is reserved for *user-visible breakage*: frozen leaderboards, failed joins, wrong scores.
Redis degradation is a ticket, not a page, because the system is designed to survive it —
consistent with treating it as `degraded` rather than unready ([`05`](05-realtime-and-scale.md) §5.4).

---

## 7. Dashboard

One page, top to bottom, ordered by "what do I look at first":

1. **Now** — active sessions, open connections, participants joined (5 min).
2. **Realtime health** — broadcast lag p50/p99, frames sent by type, **frames dropped**.
3. **Scoring** — answers by outcome, scoring latency p50/p99, score drift.
4. **Dependencies** — Redis and DB latency, leaderboard source split, bus published-vs-received.
5. **Requests** — RED metrics by route.

Panel 2's *frames dropped* and panel 4's *leaderboard source* are the two panels that catch the
failures unique to this system. A conventional dashboard has neither.

---

## 8. Diagnosing a real complaint

**"The leaderboard froze for everyone in one session."**

1. `quiz_broadcast_lag_seconds` p99 — if it is high, fan-out is behind. If it is normal,
   frames are being sent and the problem is downstream (client or proxy).
2. `quiz_frames_dropped_total{reason="queue_full"}` — if rising, consumers are too slow;
   check whether one session has an outlier participant count.
3. `quiz_bus_events_total` published vs. received — if the ratio broke, an instance lost its
   subscription. Restart it; the reconnect loop should have handled it, so that is also a bug
   to file.
4. Log query `session_id=<id> severity>=WARNING` — the degradation events are there.
5. `quiz_leaderboard_reads_total{source="postgres"}` — non-zero means we are in fallback, so
   cross-instance updates were never arriving in the first place.

Each step eliminates one layer, in the order the layers can fail.
