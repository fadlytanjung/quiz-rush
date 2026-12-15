# 10 — Admin console, AI generation, simulated players

Three capabilities that sit beside the real-time core rather than inside it: an authenticated
admin surface, LangGraph-based quiz generation, and server-side test players.

They exist because running the system revealed three gaps that no amount of backend correctness
closed:

1. **A finished session was a dead end.** Recovering meant going back to a terminal to reseed and
   copy a host token that is deliberately shown only once.
2. **There was no way to author content.** The only quiz came from a seed script.
3. **A live leaderboard could not be demonstrated by one person** without opening six browser
   windows.

---

## 1. What is built

| | |
|---|---|
| **Admin authentication** | Password → signed admin token. **Off unless configured** |
| **Quiz management** | Create, inspect (with the answer key), append questions, delete questions and quizzes |
| **AI generation** | LangGraph `plan → author → validate`, Gemini via LangChain structured output |
| **Session control** | Create / start / next / end **any** session, without its host token |
| **Simulated players** | Server-side bots that join and answer through the real scoring path |

Still mocked: admin identity is one shared password, not user accounts
([`00`](00-overview.md) §1.2).

---

## 2. Admin authentication

### 2.1 Off by default

`ADMIN_PASSWORD` is empty by default, and empty means the entire admin API is switched off —
`/admin/capabilities` reports `admin_enabled: false` and every other admin route returns `403`.

**An admin API that ships enabled with a known default password is worse than no admin API.** So
the safe state is the default one, and enabling it is a deliberate act. `test_admin.py::test_admin_disabled_by_default`
pins this, and the test fixtures blank the variable so the assertion cannot pass by accident on
a developer's machine.

### 2.2 The token

Same HMAC construction as participant tokens (`app/core/security.py`), different prefix:

| Token | Prefix | Lifetime | Grants |
|---|---|---|---|
| `participant_token` | `pt_` | 6 h | One participant's stream |
| `host_token` | `ht_` | Session | One session's lifecycle |
| `admin_token` | `ad_` | 12 h | Everything admin |

Distinct prefixes mean one credential can never be presented as another — asserted in
`test_a_participant_token_is_not_an_admin_token`. The password comparison is constant-time, and
a wrong password returns the same error as a disabled API, so there is nothing to probe.

The token lives in `sessionStorage` and dies with the tab. For a bearer credential that can drive
any live session, a 12-hour token in `localStorage` would be a standing invitation on a shared
laptop.

### 2.3 Admin bypasses the host token — without weakening it

`SessionService.authorise_host(..., as_admin=True)` returns the session without checking the host
token. `as_admin` is set **only** by the admin router, and only after the admin dependency has
already verified an admin token.

This is the fix for gap (1). An authenticated admin should not need a credential that was printed
once, hours ago, in a tab they have since closed. The host-token path is untouched for a host who
is not an admin, we still store only the hash ([`03`](03-data-model.md) §2.3), and
`test_host_token_path_still_works` asserts the bypass did not open the ordinary route.

---

## 3. AI quiz generation

### 3.1 The graph

```mermaid
flowchart LR
    P["plan<br/>build the prompt"] --> A["author<br/>Gemini, structured output"]
    A --> V["validate<br/>repair, drop, shuffle"]
    V --> E["END"]
```

`author` is the **only** node that touches a model. `plan` and `validate` are ordinary Python —
which is why [`test_generation.py`](../backend/tests/test_generation.py) has 16 tests and needs
no network and no API key.

It is a graph rather than three function calls because the next steps are already visible: a
review node that critiques and revises, and a retry edge when validation drops too many
questions. Those are edges to add, not a rewrite.

All model access goes through `app/providers/llm.py` — LangChain `with_structured_output`, never
raw REST to Gemini. One place for model choice, keys and retries.

### 3.2 The decision that matters: ask for text, not an index

`GeneratedQuestion.correct_answer` is the answer **text**, copied from `choices`. It is never an
index.

Asking a model for an index invites two failures at once: off-by-one errors, and a strong bias
toward emitting `0`. Asking for the text sidesteps both — the model names the answer it means,
and the server shuffles the options and computes the index itself.

**Position bias becomes structurally impossible rather than something the prompt merely
discourages.** `test_shuffle_breaks_position_bias` generates 40 questions whose answer is always
listed first and asserts the resulting indices are not all zero.

This was not a hypothetical. The hand-written seed data in this very repo originally had
`correct_index = 0` for all ten questions — a demo a learner could beat by always picking A.

### 3.3 Validation is where the value is

`_validate` handles real failures seen from real models:

| Problem | Action |
|---|---|
| `correct_answer` is not in `choices` (the model paraphrased its own option) | **Drop** — unrecoverable |
| `correct_answer` differs only in case | **Repair** — match case-insensitively |
| Duplicate options | **Repair** — dedupe |
| Fewer than 2 options after deduping | **Drop** |
| The same prompt twice in one quiz | **Drop** the later one |

Everything the validator keeps satisfies the `questions` CHECK constraints by construction
([`03`](03-data-model.md) §2.2), so a generation can never fail at the database boundary —
asserted by `test_every_surviving_question_satisfies_the_db_constraints`.

**Warnings are surfaced, not swallowed.** The response carries `requested_count` alongside
`question_count` plus every warning, and the UI shows the shortfall in red. A generation that
silently drops half its output looks exactly like one that worked, and an admin needs to tell
those apart.

### 3.4 Failure modes

| Situation | Response |
|---|---|
| `GEMINI_API_KEY` unset | `503 generation_unavailable`. The UI hides the form and explains |
| Model error or timeout | `502 generation_failed` — an upstream failure is not our 500 |
| Everything failed validation | `502 generation_failed` with the warnings in `details` |

Generation is entirely optional: with no key, every other feature works unchanged.

---

## 4. Simulated players

### 4.1 What they are

Real participants. Real rows in `participants` (flagged `is_bot`), real answers through
`SessionService.submit_answer`, real scores. **Nothing about scoring is special-cased for them.**

That is the whole point. If the bots climb the leaderboard, the leaderboard works — because
there is only one path and they are on it. A mock that bypassed scoring would prove nothing.

### 4.2 How they play

They subscribe to the event bus and react to `question_started`, exactly as a client would,
rather than running on a timer that knows the quiz schedule.

They cannot read the answer from the frame — `question_started` deliberately omits
`correct_index` ([`04`](04-api-contract.md) §4.3) — so they read it from the database. That is
the one privilege of running server-side, and it means the frame contract is not bent to
accommodate them.

Three knobs: **count**, **accuracy** (0.0–1.0), and **think time**. Delays are jittered so bots
do not answer on the same frame; otherwise the leaderboard would jump once rather than climb,
which would hide the coalescing behaviour the demo exists to show. A bot occasionally misses the
deadline, so the late path gets exercised too.

### 4.3 Honest constraints

- **The registry is process-local.** With several instances, each would schedule its own answer
  for the same bot. That is *safe* — `UNIQUE(participant_id, question_id)` collapses the
  duplicates to one scored answer (F4 AC-3) — but the winner is whichever instance got there
  first. For a demo tool that is fine, and it is an incidental proof that idempotency works.
- **Capped** at `SIMULATION_MAX_BOTS` (default 50), admin-gated.
- **Stopping them keeps their scores.** Deleting their rows mid-session would rewrite a
  leaderboard people are looking at.
- **Names come from a pool** with a numeric suffix on collision, checked against *every*
  participant in the session. An earlier version checked only the in-process bot registry, so a
  session containing a human called Maya silently produced fewer bots than requested —
  `test_bots_do_not_collide_with_a_human_name` exists because of that bug.

---

## 5. Features and acceptance criteria

### F10 — AI quiz generation · **Built**

| # | Criterion | Test |
|---|---|---|
| AC-1 | A topic and a count produce a stored quiz with that many validated questions | verified live; `test_generation.py` covers the pipeline without a model |
| AC-2 | The answer index is computed after shuffling, never taken from the model | `test_answer_index_is_computed_after_shuffling` |
| AC-3 | Correct answers are distributed across positions | `test_shuffle_breaks_position_bias` |
| AC-4 | A question whose `correct_answer` is not among its choices is dropped with a warning | `test_drops_question_whose_answer_is_not_a_choice` |
| AC-5 | Duplicate options and duplicate prompts are repaired or dropped | `test_duplicate_choices_are_deduped`, `test_duplicate_prompts_are_dropped` |
| AC-6 | Everything stored satisfies the DB constraints | `test_every_surviving_question_satisfies_the_db_constraints` |
| AC-7 | Without a key, generation returns 503 and nothing else breaks | `test_generation_unavailable_without_a_key` |

### F11 — Admin console · **Built**

| # | Criterion | Test |
|---|---|---|
| AC-1 | Admin is disabled unless `ADMIN_PASSWORD` is set | `test_admin_disabled_by_default` |
| AC-2 | The right password returns a token; the wrong one returns 403 | `test_login_succeeds_with_the_right_password`, `test_login_rejects_the_wrong_password` |
| AC-3 | Every admin route rejects a missing or forged token | `test_admin_routes_require_a_token` |
| AC-4 | A participant token is not accepted as an admin token | `test_a_participant_token_is_not_an_admin_token` |
| AC-5 | An admin drives any session without its host token | `test_admin_drives_a_session_without_the_host_token` |
| AC-6 | The host-token path still works for a non-admin host | `test_host_token_path_still_works` |
| AC-7 | Deleting a question closes the position gap | `test_deleting_a_question_closes_the_position_gap` |
| AC-8 | Appended questions continue the position sequence | `test_questions_append_without_colliding` |
| AC-9 | Starting an ended session reports `session_ended`, not "already started" | `test_starting_an_ended_session_says_ended` |

### F12 — Simulated players · **Built**

| # | Criterion | Test |
|---|---|---|
| AC-1 | Bots are real participants and appear on the leaderboard immediately | `test_bots_join_as_real_participants` |
| AC-2 | Bot names never collide with a human's | `test_bots_do_not_collide_with_a_human_name` |
| AC-3 | Bots are refused on an ended session | `test_bots_rejected_on_an_ended_session` |
| AC-4 | **Bots actually score, through the real path, with no drift** | `test_bots_actually_answer_and_score` |
| AC-5 | Stopping bots keeps their scores | `test_clearing_bots_keeps_their_scores` |

---

## 6. API

All under `/api/v1/admin`, all requiring `Authorization: Bearer <admin_token>` except the first two.

| Endpoint | Purpose |
|---|---|
| `GET /capabilities` | Public. Is admin on? Is generation on? |
| `POST /login` | Password → admin token |
| `GET /quizzes` · `GET /quizzes/{id}` | List / inspect **with the answer key** |
| `POST /quizzes` · `DELETE /quizzes/{id}` | Create / delete |
| `POST /quizzes/{id}/questions` | Append questions |
| `DELETE /quizzes/{id}/questions/{qid}` | Delete one question, compacting positions |
| `POST /quizzes/generate` | **AI generation** |
| `GET /sessions?include_ended=` | List sessions with participant and bot counts |
| `POST /sessions?quiz_id=` | Create a session |
| `POST /sessions/{id}/start` · `/next` · `/end` | Lifecycle, no host token needed |
| `POST /sessions/{id}/bots` · `DELETE .../bots` | Add / stop simulated players |

---

## 7. Configuration

| Variable | Default | Effect |
|---|---|---|
| `ADMIN_PASSWORD` | *(empty)* | **Empty disables the admin API entirely** |
| `GEMINI_API_KEY` | *(empty)* | Empty disables generation; everything else works |
| `GEMINI_MODEL` | `gemini-3.1-flash-lite` | |
| `SIMULATION_MAX_BOTS` | `50` | Per-session cap |
| `ADMIN_TOKEN_TTL_SECONDS` | `43200` | 12 hours |

**In production, set `ADMIN_PASSWORD` to something real or leave it empty.** There is no default
to forget to change — leaving it empty leaves the API off, which is the safe failure.

---

## 8. Using it

```bash
make dev
```

Open http://localhost:5173/admin and sign in with `ADMIN_PASSWORD` (`admin` in the local
`.env.example`).

The one-person live demo:

1. **Generate with AI** — type a topic, press Generate. A validated quiz appears in the list.
2. **Launch** it — you get a join code.
3. Expand the session, drag **Accuracy** to ~70%, press **Add players**. Five bots join.
4. Join yourself at `/` with the code, in another window.
5. Press **Start**, then **Next** between questions.

The leaderboard re-ranks live as the bots answer around you — with one browser window and no
second person.
