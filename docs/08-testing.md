# 08 — Testing

Every acceptance criterion in [`02-features.md`](02-features.md) names a test. This document
says how the suite is built and how to run it.

---

## 1. Strategy

The pyramid is deliberately weighted toward the middle. Pure unit tests are cheap but this
system's bugs do not live in pure functions — they live in *concurrency*, *ordering*, and
*fan-out*. So the bulk of the suite drives real WebSocket clients against a real app instance.

**133 test functions, 175 collected** — the difference is parametrisation (the composite-score
round-trip alone covers 24 combinations).

| Level | Files | Functions | What it covers | Speed |
|---|---|---|---|---|
| **Unit** — no I/O at all | `test_generation`, parts of `test_scoring` / `test_leaderboard` | ~25 | Scoring arithmetic, composite encode/decode, **the AI generation validator** (no model, no key) | <1 ms |
| **Integration** — real Postgres | `test_admin`, `test_session_flow`, `test_observability`, `test_seed` | ~52 | Repositories, services end to end, REST, the admin API | ~10 ms |
| **In-process realtime** | `test_hub`, `test_bus` | 14 | Backpressure, coalescing, room hygiene, cross-instance delivery | ~10 ms |
| **Realtime over real sockets** | `test_ws`, `test_host_stream` | 30 | Join, answer, broadcast, reconnect, host stream, reload | ~50 ms |
| **Concurrency** (`@pytest.mark.slow`) | 2 | 2 | Parallel duplicate submits; bots scoring through the real path | ~1 s |

**No mocks of our own code.** Repositories run against a real database, and the pub/sub bus runs
its in-process implementation — which is production code on the single-instance path, not a test
double (ADR-007). Even the clock is real: the services take `received_at` as a parameter rather
than reading a clock themselves, so a late answer is tested by passing a later timestamp.

Tables are **truncated** between tests rather than wrapped in a rollback. The services under test
commit, and a SAVEPOINT dance to undo their commits would change the very behaviour the tests
assert on — the duplicate-answer path depends on what a real commit does.

---

## 2. AC trace table

Nothing is tested "in general". Every test is named for the criterion it proves, so a failure
names the broken requirement rather than the broken function.

| Feature | AC | Test |
|---|---|---|
| F1 Join | AC-1…AC-7 | `test_session_flow.py::test_join_by_code`, `::test_join_unknown_code`, `::test_join_ended_session`, `::test_duplicate_name_rejected`, `::test_same_name_different_sessions`, `::test_join_code_case_insensitive`, `::test_session_full` |
| F2 Multi-participant | AC-1…AC-5 | `test_ws.py::test_many_participants_one_room`, `::test_participant_joined_broadcast`, `test_bus.py::test_cross_instance_delivery`, `test_ws.py::test_disconnect_cleans_room`, `::test_multiple_sockets_one_participant` |
| F3 Lifecycle | AC-1…AC-6 | `test_session_flow.py::test_start_session`, `::test_next_question`, `::test_next_past_last_ends_session`, `::test_host_token_required`, `::test_double_start_rejected`, `test_ws.py::test_lifecycle_broadcasts` |
| F4 Scoring | AC-1…AC-8 | `test_scoring.py::test_correct_and_incorrect`, `::test_speed_bonus_decay`, `::test_double_submit_is_idempotent`, `::test_concurrent_duplicate_submits`, `::test_answer_wrong_question`, `::test_late_answer_scores_zero`, `::test_total_equals_sum_of_awards`, `::test_invalid_choice_index` |
| F5 Leaderboard | AC-1…AC-7 | `test_leaderboard.py::test_ordering`, `test_ws.py::test_leaderboard_broadcast`, `test_leaderboard.py::test_tie_break_by_first_to_reach`, `::test_version_monotonic`, `::test_own_rank_included_outside_top_n`, `::test_rebuild_matches_db`, `::test_degrades_to_postgres` |
| F6 Reconnect | AC-1…AC-5 | `test_ws.py::test_reconnect_resumes_participant`, `::test_reconnect_snapshot`, `::test_answer_survives_reconnect`, `test_bus.py::test_cross_instance_delivery`, `test_ws.py::test_bad_token_rejected` |
| F7 Backpressure | AC-1…AC-4 | `test_hub.py::test_queue_sheds_oldest`, `::test_slow_consumer_isolated`, `::test_idle_ping`, `::test_room_removed_when_empty` |
| F8 Observability | AC-1…AC-4 | `test_observability.py::test_metrics_endpoint`, `::test_request_id_propagates`, `::test_health_endpoints`, `::test_scoring_latency_histogram` |
| F9 Seed | AC-1 | `test_seed.py::test_seed_idempotent` |
| F10 Generation | AC-1…AC-7 | `test_generation.py` (16 tests, no model call needed) |
| F11 Admin | AC-1…AC-9 | `test_admin.py` |
| F12 Simulated players | AC-1…AC-5 | `test_admin.py::test_bots_join_as_real_participants`, `::test_bots_actually_answer_and_score` |

---

## 3. The tests that matter most

Three tests carry more weight than the rest, because they are the ones that would catch the
failures that would actually embarrass us.

### `test_concurrent_duplicate_submits` (F4 AC-4)

Fires the same answer eight times **in parallel** through `asyncio.gather`, each on its own
database session (a shared session would serialise the writes and the race would never happen),
and asserts: exactly one `answers` row, one score increment, and eight identical responses. This
is the test that proves `ON CONFLICT DO NOTHING` beats check-then-insert. It would fail
immediately against a `SELECT ... IF NOT EXISTS ... INSERT` implementation — which is precisely
why it exists.

### `test_leaderboard_broadcast` (F5 AC-2)

Connects three sockets, submits an answer on one, and asserts the other two receive a
`leaderboard` frame with the new score within one flush interval plus a margin. It is the only
test that proves the *product claim* — that the leaderboard updates in real time — end to end,
through the bus, the hub, and the socket.

### `test_degrades_to_postgres` (F5 AC-7)

Kills the Redis provider mid-session and asserts the leaderboard still returns correct, ordered
standings from Postgres. Degradation paths are the code that only runs during an incident;
untested, they are the code most likely to be broken when it finally runs.

---

## 4. Running both provider implementations

The Redis-backed and in-process providers must behave identically, or ADR-007 is a lie. The
provider-level suites are parameterised over both:

```python
@pytest.fixture(params=["memory", "redis"])
async def leaderboard_store(request): ...
```

The `redis` parameter is skipped automatically when `REDIS_URL` is unset, so
`pytest` passes with no infrastructure and covers both when `make up` is running. CI runs the
full matrix.

---

## 5. Running the tests

```bash
cd backend

make test                  # everything (175 tests)
make test-fast             # skip the ones marked slow (concurrency)
uv run pytest tests/test_scoring.py -v
uv run pytest -k idempotent -v
make test-cov              # coverage report
```

**Requirements.** Postgres must be reachable (`make up` provides it). Redis is optional — its
tests skip cleanly without it. **No Gemini key is needed**: the generation pipeline puts the model
in exactly one node, so the 16 tests covering prompt-building and validation run offline. The
suite creates and drops a `quizrush_test` database per run, on the server `DATABASE_URL` points
at (environment or `backend/.env`); `TEST_DATABASE_URL` overrides it.

The fixtures blank `ADMIN_PASSWORD` and `GEMINI_API_KEY` at import time, so results never depend
on what a developer happens to have in their `.env` — a test that passes only on one machine is
not a test.

---

## 6. What is not tested, and why

| Not tested | Why |
|---|---|
| Frontend unit tests | The client holds no business logic worth unit-testing — it renders server state. The behaviour that matters is covered by the server tests and verified manually in the two-window demo |
| Load tests | A `k6` script would be the right tool and is the first thing to add. The scaling argument in [`05`](05-realtime-and-scale.md) is reasoned from complexity analysis, **not measured at scale** — stated plainly rather than implied |
| Redis failover mid-write | Needs a fault-injection proxy (toxiproxy). The *unavailable* path is tested; the *fails halfway* path is not |
| Browser matrix | One Chromium-based check. Not a cross-browser deliverable |

Claiming a system is scalable without a load test would be overclaiming. The design is built for
it and the complexity analysis supports it; the measurement is honest future work.
