# 02 — Features and acceptance criteria

Every AC below names the test that proves it. The trace table lives in
[`08-testing.md`](08-testing.md) §2; this document is the source of the requirements themselves.

Legend: **Built** · *Mocked* (stubbed at a real boundary) · ~~Out of scope~~

---

## F1 — Join a session by code · **Built**

A learner joins a running or lobby-state quiz session using a short, human-readable code.

| # | Acceptance criterion | Test |
|---|---|---|
| AC-1 | `POST /sessions/join` with a valid code returns a participant token, a session snapshot, and the current leaderboard | `test_session_flow.py::test_join_by_code` |
| AC-2 | An unknown code returns `404 session_not_found` — never a generic 500 | `test_session_flow.py::test_join_unknown_code` |
| AC-3 | Joining an `ended` session returns `409 session_ended` | `test_session_flow.py::test_join_ended_session` |
| AC-4 | A display name already taken *in that session* returns `409 name_taken` | `test_session_flow.py::test_duplicate_name_rejected` |
| AC-5 | The same name in a *different* session is accepted | `test_session_flow.py::test_same_name_different_sessions` |
| AC-6 | Join codes are case-insensitive on input and stored uppercase | `test_session_flow.py::test_join_code_case_insensitive` |
| AC-7 | A session at `max_participants` returns `409 session_full` | `test_session_flow.py::test_session_full` |

**Notes.** The code is 6 characters from an unambiguous alphabet (no `0/O`, no `1/I/L`) so it can
be read aloud in a classroom. Codes are unique among *non-ended* sessions only — an ended
session releases its code for reuse.

---

## F2 — Many participants, one session · **Built**

Multiple learners occupy the same session concurrently, across multiple server instances.

| # | Acceptance criterion | Test |
|---|---|---|
| AC-1 | N sockets in one session each receive every broadcast for that session | `test_ws.py::test_many_participants_one_room` |
| AC-2 | A participant joining mid-session is announced to everyone already connected | `test_ws.py::test_participant_joined_broadcast` |
| AC-3 | A socket registered on instance A receives an event published by instance B | `test_bus.py::test_cross_instance_delivery` |
| AC-4 | A disconnect removes the socket from the room and leaves no reference behind | `test_ws.py::test_disconnect_cleans_room` |
| AC-5 | A participant may hold more than one socket (two tabs); each gets every frame once | `test_ws.py::test_multiple_sockets_one_participant` |

---

## F3 — Host-controlled session lifecycle · **Built**

A host starts the session, advances through questions, and ends it.

| # | Acceptance criterion | Test |
|---|---|---|
| AC-1 | `POST /sessions/{id}/start` moves `lobby → active` and opens question 0 | `test_session_flow.py::test_start_session` |
| AC-2 | `POST /sessions/{id}/next` advances the index and stamps a fresh `question_started_at` | `test_session_flow.py::test_next_question` |
| AC-3 | `next` past the final question ends the session | `test_session_flow.py::test_next_past_last_ends_session` |
| AC-4 | Host endpoints without a valid `host_token` return `403 forbidden` | `test_session_flow.py::test_host_token_required` |
| AC-5 | `start` on an already-active session returns `409 invalid_state` — it never re-opens question 0 | `test_session_flow.py::test_double_start_rejected` |
| AC-6 | Every lifecycle transition is broadcast to all participants | `test_ws.py::test_lifecycle_broadcasts` |

**State machine.** `lobby → active → ended`. Terminal is terminal: nothing reopens an ended
session.

---

## F4 — Real-time scoring · **Built**

Answers are scored by the server the moment they arrive.

| # | Acceptance criterion | Test |
|---|---|---|
| AC-1 | A correct answer awards `base_points` plus a speed bonus; an incorrect one awards 0 | `test_scoring.py::test_correct_and_incorrect` |
| AC-2 | The speed bonus decays linearly from full at t=0 to zero at the question's time limit | `test_scoring.py::test_speed_bonus_decay` |
| AC-3 | **Submitting the same question twice never double-scores.** The second call returns the first result unchanged | `test_scoring.py::test_double_submit_is_idempotent` |
| AC-4 | Concurrent duplicate submissions (same participant, same question, in parallel) produce exactly one answer row | `test_scoring.py::test_concurrent_duplicate_submits` |
| AC-5 | An answer for a question that is not the current one returns `409 question_not_active` | `test_scoring.py::test_answer_wrong_question` |
| AC-6 | An answer after the server deadline scores 0 and is marked `late` | `test_scoring.py::test_late_answer_scores_zero` |
| AC-7 | The participant's stored total always equals the sum of their awarded points | `test_scoring.py::test_total_equals_sum_of_awards` |
| AC-8 | `choice_index` outside the question's option range returns `422` | `test_scoring.py::test_invalid_choice_index` |

**The scoring formula** (`app/services/scoring.py`, normative):

```
elapsed_ms   = server_receipt_time - question_started_at
limit_ms     = question.time_limit_seconds * 1000

if not correct or elapsed_ms > limit_ms:
    points = 0
else:
    ratio  = 1.0 - (elapsed_ms / limit_ms)          # 1.0 instant, 0.0 at the buzzer
    points = base_points + round(speed_bonus_max * ratio)
```

Defaults: `base_points = 100`, `speed_bonus_max = 50`. So the range is 0, or 100–150.

**Why linear rather than exponential decay:** a learner should be able to explain their own
score. "Answer faster, get up to 50 more" is explainable; a decay curve is not.

---

## F5 — Real-time leaderboard · **Built**

| # | Acceptance criterion | Test |
|---|---|---|
| AC-1 | The leaderboard lists all participants ordered by score descending | `test_leaderboard.py::test_ordering` |
| AC-2 | A score change reaches every connected participant within one flush interval (default 150 ms) | `test_ws.py::test_leaderboard_broadcast` |
| AC-3 | Ties are broken by who reached the score first | `test_leaderboard.py::test_tie_break_by_first_to_reach` |
| AC-4 | Every frame carries a monotonic `version`; a client ignores any frame older than the last it rendered | `test_leaderboard.py::test_version_monotonic` |
| AC-5 | The frame carries the top `N` (default 20) plus **the requesting participant's own rank**, even when they are outside the top N | `test_leaderboard.py::test_own_rank_included_outside_top_n` |
| AC-6 | The Redis leaderboard can be rebuilt from Postgres and produces identical ordering | `test_leaderboard.py::test_rebuild_matches_db` |
| AC-7 | With Redis unavailable, the leaderboard is served from Postgres with the same ordering | `test_leaderboard.py::test_degrades_to_postgres` |

**Why "own rank" is in the frame:** in a 300-person session most learners are never in the top
20, and a leaderboard that never mentions you is demotivating. Computing it costs one `ZREVRANK`.

---

## F6 — Reconnect and resume · **Built**

| # | Acceptance criterion | Test |
|---|---|---|
| AC-1 | A client reconnecting with its participant token resumes the same participant — no duplicate row, no score reset | `test_ws.py::test_reconnect_resumes_participant` |
| AC-2 | On reconnect the client receives a full snapshot: session state, current question, elapsed time, standings | `test_ws.py::test_reconnect_snapshot` |
| AC-3 | An answer submitted before the disconnect is still reflected after it | `test_ws.py::test_answer_survives_reconnect` |
| AC-4 | Reconnecting to a *different* instance works identically | `test_bus.py::test_cross_instance_delivery` |
| AC-5 | An expired or tampered token closes the socket with `1008` and code `unauthenticated` | `test_ws.py::test_bad_token_rejected` |

---

## F7 — Backpressure and connection hygiene · **Built**

| # | Acceptance criterion | Test |
|---|---|---|
| AC-1 | Each connection has a bounded send queue; when full, the **oldest** frame is dropped, never the newest | `test_hub.py::test_queue_sheds_oldest` |
| AC-2 | A slow consumer never blocks the publisher or any other connection | `test_hub.py::test_slow_consumer_isolated` |
| AC-3 | Idle sockets receive a server ping every 30 s; a socket that fails to send is closed and unregistered | `test_hub.py::test_idle_ping` |
| AC-4 | Closing the last socket of a session removes the room entry (no unbounded dict growth) | `test_hub.py::test_room_removed_when_empty` |

**Why drop the oldest:** every frame we drop is a leaderboard snapshot, and the newest snapshot
strictly supersedes the older one. Dropping the *newest* would be the wrong choice — it would
leave the client with stale data. This is why the protocol sends snapshots rather than deltas.

---

## F8 — Observability · **Built**

| # | Acceptance criterion | Test |
|---|---|---|
| AC-1 | `/metrics` exposes Prometheus counters, gauges, and histograms per [`06`](06-observability.md) §2 | `test_observability.py::test_metrics_endpoint` |
| AC-2 | Every HTTP response and every log line carries a `request_id` | `test_observability.py::test_request_id_propagates` |
| AC-3 | `/health` reports liveness; `/health/ready` reports Postgres and Redis reachability separately | `test_observability.py::test_health_endpoints` |
| AC-4 | Answer scoring latency is recorded as a histogram, not an average | `test_observability.py::test_scoring_latency_histogram` |

---

## F9 — Demo seed data · *Mocked*

A seed script (`backend/scripts/seed.py`) creates a 10-question English vocabulary quiz and an
open session with the fixed code `DEMO01`, so the demo is one command and the video has
something to show. There is no authoring UI; that is the mocked part of the system.

| # | Acceptance criterion | Test |
|---|---|---|
| AC-1 | `make seed` is idempotent — running it twice leaves one demo quiz and one open session | `test_seed.py::test_seed_idempotent` |

---

## F10–F12 — admin, AI generation, simulated players

Specified in [`10-admin-and-generation.md`](10-admin-and-generation.md) §5, with the same
AC-to-test discipline. They live in their own document because they sit beside the real-time
core rather than inside it, and the challenge is assessed on the core.

## Explicitly out of scope

~~Learner accounts and cross-session history~~ · ~~Real admin identity (it is one shared
password)~~ · ~~Anti-cheat beyond server-owned timing~~ · ~~Payments~~ · ~~Push notifications~~

Each was cut to keep the real-time core — the thing being assessed — complete rather than
leaving several halves.
