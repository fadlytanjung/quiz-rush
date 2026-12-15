# 09 — AI collaboration

> **Required deliverable.** Which AI tools were used, for what, how the output was verified, and
> where it was wrong.

The challenge asks for this section and says the *verification* part is critical. So this
document leads with the bugs — including the ones the AI introduced and the ones it found — and
what caught each of them.

---

## 1. Tools and division of labour

| Tool | Used for |
|---|---|
| **Claude Code (Opus)** | The main partner. Architecture discussion, the SDD documents, the backend and frontend implementation, the test suite, the deployment scripts. Run in an agentic loop with shell access, so it could run its own code and read its own failures |
| **GitHub Copilot** | Line-level completion inside the editor while refining — mostly repetitive shapes (repository methods, Pydantic models, Tailwind class strings) |

The split that worked: **AI writes the mechanical layers, a human owns the decisions.** Every
ADR in [`01`](01-architecture.md) §6 was a deliberate choice, several of them made *against* the
model's first suggestion (§4 below). The model was very good at "write the repository layer that
implements this schema" and needed supervision on "what should the schema be".

---

## 2. Where AI was used, concretely

| Area | AI's role | What that means |
|---|---|---|
| SDD docs (`docs/00`–`08`) | **Heavy** — drafted from an outline and a running conversation about the design | Structure and prose largely generated; every technical claim checked against the code, and several corrected when the code changed (§5) |
| Migrations, models, schemas | **Heavy** — near-complete generation from the data model | Mechanical once the schema was decided. The partial unique index and the functional CI index were human calls |
| `services/scoring.py` | **Moderate** | The formula was specified by hand (linear, explainable); the model wrote the implementation and the parametrised tests |
| `realtime/hub.py`, `bus.py` | **Moderate** — generated against a described design | The coalescing design, the drop-oldest rule and ADR-005 were specified before any code was written |
| `repositories/leaderboard_repo.py` | **Collaborative** | The composite-score encoding was a human idea; the model wrote the encode/decode, the Lua script, and the precision analysis (which was then checked by hand — §3.4) |
| Test suite | **Heavy** — ~120 tests | The AC trace table was specified first, so tests were generated against named requirements rather than against the implementation |
| Frontend | **Heavy** | The clearest win. React + Tailwind + Motion is exactly the kind of well-trodden surface where generation is fast and errors are visible immediately |
| Deployment scripts | **Moderate** | Generated, then corrected: the first draft printed generated secrets to stdout (§4.4) |

---

## 3. Verification — what actually caught the bugs

Generated code that has not been run is a guess. Everything below was found by *running* things.

### 3.1 The end-to-end smoke test caught a real crash

Before writing any formal tests, I had the agent run a script that drove the real API: join two
learners, open two sockets, start the session, answer, retry the answer, advance, end.

The retry crashed the socket:

```
sqlalchemy.exc.MissingGreenlet: greenlet_spawn has not been called;
can't call await_only() here. Was IO attempted in an unexpected place?
  File "app/services/session_service.py", line 327, in submit_answer
    choice_index=answer.choice_index,
```

**Cause.** On the duplicate path the service called `await self.s.rollback()`, which expires
every ORM object in the session. Building the response frame afterwards read `answer.*`, which
triggered a lazy reload — sync I/O inside an async context.

**Why it mattered more than an average bug.** The duplicate path *is* the flaky-connection retry
path. It is the exact code that exists to make a bad mobile connection safe, and it was the one
path that killed the socket. It also only fires on the second submission, so no unit test of
"does scoring work" would have found it.

**Fix.** Snapshot the answer into plain locals before any transaction boundary, and commit
rather than roll back on the duplicate path (`ON CONFLICT DO NOTHING` leaves the transaction
healthy, and `expire_on_commit=False` then keeps `participant` usable). Re-ran the smoke test:
the retry now returns `duplicate=true` with the *original* result, and the score stays 147
rather than doubling to 294.

### 3.2 A test written for a specific risk caught a cardinality bug

I asked for a test asserting that Prometheus labels use the route *template*, because
unbounded label cardinality is a failure that looks fine in development and kills the metrics
store in production. It failed immediately:

```
assert '/api/v1/sessions/{join_code}' in body
# actual label: route="/api/v1/sessions/74M94J"
```

**Cause.** The middleware read `request.scope["route"]` *before* `await call_next(...)`. The
router sets that key when it matches, so the lookup always missed and silently fell back to the
raw path — one time series per join code, per session id.

**Fix.** Resolve the template after the response, and collapse unmatched paths (404s) to a single
`"unmatched"` bucket so random URLs cannot mint series either.

This is the clearest example of the pattern that worked: **the AI wrote plausible code and a test
derived from a stated risk found it.** Neither half would have caught it alone.

### 3.3 Running the same suite against both provider implementations

[ADR-007](01-architecture.md#adr-007-every-external-dependency-has-an-in-process-implementation)
claims the Redis and in-process stores are interchangeable. A claim like that decays silently, so
the store tests are parameterised over both (`test_leaderboard.py::store`) and CI runs the
matrix. Verified in both directions:

```
REDIS_URL=redis://localhost:6380/1  →  122 passed
REDIS_URL=                          →  116 passed, 6 skipped
```

### 3.4 Checking the model's arithmetic by hand

The model produced the precision argument for the composite score encoding — "doubles carry 53
bits, so this is exact up to ~9,000,000 points". That is the kind of confident claim that is
easy to generate and expensive to be wrong about, so it was checked two ways: by hand
(2^53 ≈ 9.007e15, ÷ 1e9 = 9.007e6 ✓) and by a parametrised round-trip test across the full
realistic range (`test_composite_roundtrip`). Both held.

### 3.5 Looking at the UI, not just building it

`pnpm build` passing says nothing about whether a screen is usable. I drove the real app through
Chrome DevTools Protocol — join, start, answer — and looked at the screenshots. The functional
path was correct, and one thing was visibly wrong that no test would have flagged: **gold, silver
and bronze medals were showing on players with zero points**, which reads as a bug. Fixed to
award medals only once someone has actually scored.

### 3.6 Concurrency asserted, not assumed

The exactly-once guarantee is the product's credibility. `test_concurrent_duplicate_submits`
fires eight parallel submissions, each on its own database session, and asserts exactly one
`answers` row and eight identical responses. It is written to **fail** against a check-then-insert
implementation — a test that cannot fail against the wrong implementation is not evidence.

### 3.7 Two more bugs, from using the product rather than reading it

The admin console, AI generation and simulated players (§8, [`10`](10-admin-and-generation.md))
were added after the core was finished, and the trigger was **using it**: the demo session had
ended, and recovering meant going back to a terminal for a host token that is deliberately shown
only once. Two genuine bugs surfaced immediately:

1. **"This session has already started" on an ended session.** `start` collapsed *ended* and
   *active* into one `invalid_state`, so a host whose quiz had finished was told to look for a
   Stop button that does not exist. Split into a distinct `session_ended`
   (`test_starting_an_ended_session_says_ended`).
2. **The host console kept a dead session forever.** It never re-checked whether its stored
   session was still live, so it displayed a stale join code behind controls that all failed.
   `GET /sessions/{code}` only resolves *live* sessions, so a 404 there is the signal — the
   console now detects it and offers the one action that helps.

Then a third, from the tests rather than the UI:

3. **Bot names only checked the in-process registry, not the database.** A session containing a
   human called Maya silently produced fewer bots than requested: the batch caught the
   `IntegrityError` and moved on, so the shortfall was invisible. Fixed to seed the taken-name
   set from every participant in the session. `test_bots_do_not_collide_with_a_human_name` exists
   because of it, and it failed on the first run — which is what a test is for.

And two test bugs worth admitting, because both would have been *false confidence*:

- Two tests depended on the developer's `.env` — "is admin disabled when unconfigured?" passed or
  failed depending on whose machine ran it. The fixtures now blank `ADMIN_PASSWORD` and
  `GEMINI_API_KEY` at import time.
- One test called `client.get(path, json={})`, which httpx rejects. It failed loudly rather than
  silently, so it cost minutes rather than credibility — but it is the same class as §4.5.

---

## 4. Where I overrode the AI

These are the places the model's default was reasonable and still wrong for this system.

### 4.1 `ZINCRBY` → `ZADD`

The first leaderboard implementation used `ZINCRBY`, which is the textbook answer and what the
model reached for. It is wrong here: the authoritative total is already computed inside the
answer transaction, so incrementing separately in Redis creates a second copy that accumulates
independently — one lost or duplicated increment and it diverges from the truth permanently.

Changed to `ZADD` of the committed total. Same O(log N), and divergence becomes self-correcting
because the next answer re-asserts the right number. The docs were updated to match
([`05`](05-realtime-and-scale.md) §3.1), and `test_upsert_replaces_rather_than_accumulates`
pins it.

### 4.2 Catching `IntegrityError` → `ON CONFLICT DO NOTHING`

Both are correct for uniqueness. But a raised integrity error aborts the whole transaction,
which would take the participant-total update down with it. Handling the conflict inside the
statement keeps the transaction alive, so the duplicate path stays a normal read rather than a
recovery.

### 4.3 A per-answer broadcast

The natural generated shape is "score changed → broadcast to the room". That is
O(answers × participants) and is the thing that does not survive a 200-person session. The
coalescing flush loop ([ADR-006](01-architecture.md#adr-006-broadcasts-are-coalesced-not-per-event))
was specified before the hub was written, not retrofitted.

### 4.4 Secrets printed to stdout

The first `setup-gcp.sh` draft printed the generated database password and `APP_SECRET` in its
summary — convenient, and it would have put both in every terminal scrollback and CI log.
Rewritten to write them only into Secret Manager and print the command to read them back.

### 4.5 A test that asserted nothing

A generated test for join-code reuse contained `assert fresh["session"]["join_code"] != code or True`
— which is unconditionally true. It would have sat there looking like coverage forever. Rewritten
to assert the actual property: inserting a duplicate code raises `UniqueViolation` while the
session is live, and succeeds once it has ended.

This is the failure mode I watch for hardest. A wrong test is worse than no test, because it
reports success.

---

## 5. Keeping the docs honest

SDD means the docs are normative, which makes doc drift a correctness problem rather than a
tidiness one. Three places where the code moved and the docs were corrected to match:

1. `docs/05` §3.1 said `ZINCRBY`; the implementation uses `ZADD` (§4.1).
2. `docs/03` §2.5 and `docs/05` §5.1 said "insert and catch `IntegrityError`"; the
   implementation uses `ON CONFLICT DO NOTHING` (§4.2).
3. `docs/08` §3 described the concurrency test in general terms; updated to describe what it
   actually does (eight parallel submissions, separate sessions each).

---

## 6. What AI was good and bad at

**Good:**
- **Volume with consistency.** ~120 tests, 5 migrations, 40 backend modules and a full React
  client, all following one set of conventions. The consistency is the real win — a human writing
  this much would drift.
- **Well-trodden surfaces.** React, Tailwind, Alembic, Pydantic. Near-perfect first drafts.
- **Its own debugging loop.** Given shell access it ran the smoke test, read the traceback, and
  proposed the correct fix for §3.1 without being told what was wrong.
- **Prose.** The SDD documents would have taken far longer by hand, and the *structure* it
  produced was better than my outline.

**Bad, or needing supervision:**
- **Plausible-but-wrong defaults.** `ZINCRBY`, per-answer broadcasts, `IntegrityError` — all
  textbook-correct, all wrong for these specific constraints. The model optimises for the common
  case; the interesting decisions are exactly where this system is not the common case.
- **Confident quantitative claims.** The floating-point precision argument was right, but it was
  stated with identical confidence to things that were wrong. Any generated number got checked.
- **Tests that mirror the implementation.** Left alone, it writes tests that assert what the code
  does rather than what the requirement says. Specifying the AC trace table *first*
  ([`02`](02-features.md)) was the fix — tests were then generated against named requirements.
- **Vacuous assertions** (§4.5). Rare, and genuinely dangerous.
- **Not looking at the result.** It will happily declare a UI finished without rendering it.
  The medal bug (§3.5) was invisible to every test that passed.

---

## 7. The generation feature is itself an AI-collaboration artefact

[`docs/10`](10-admin-and-generation.md) §3 describes a LangGraph pipeline that uses a model to
write quiz questions. Building it forced the same discipline this document argues for, one level
down — and the single most important decision there came from distrusting the model by default:

**The model is asked for the correct answer as TEXT, never as an index.** Asking for an index
invites off-by-one errors and a heavy bias toward emitting `0`. Asking for the text lets the
server shuffle the options and compute the index itself, which makes position bias
*structurally impossible* rather than something a prompt discourages.

That was not hypothetical. The hand-written seed quiz in this repo originally had
`correct_index = 0` for all ten questions — a demo any learner could beat by always picking A.
The same failure, from a human, caught by reading the data rather than the code.

The validator (`_validate`) then drops or repairs what the model gets wrong: an answer that is
not among its own choices, duplicate options, duplicate questions. Those are real observed
failures, not defensive theatre, and every one is covered by a test that runs **without a model
or an API key** — which is the practical payoff of confining the model to exactly one node.

---

## 8. The process, in one line

**Specify the decisions, generate the mechanism, then run everything and look at it.**

The decisions — the schema, the invariants, the ADRs, the acceptance criteria — were made first
and by hand, because they are where this problem is actually hard. The mechanism that implements
them is where AI paid for itself many times over. And the verification is what separates the two:
five of the six bugs in §3 and §4 were found by running the code, not by reading it.
