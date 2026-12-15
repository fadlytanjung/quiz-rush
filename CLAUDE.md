# CLAUDE.md — QuizRush (root guardrails)

**QuizRush** is a real-time vocabulary quiz server for an English-learning app, built as the
response to a real-time quiz technical challenge. We do **Specs-Driven Development (SDD)**: the specs in
`docs/` are normative; the code implements them.

## Read before building
- **[`docs/00-overview.md`](docs/00-overview.md)** — scope, and where each acceptance criterion is met
- **[`docs/01-architecture.md`](docs/01-architecture.md)** — components, data flow, technology justification, **ADR-001…007**
- **[`docs/04-api-contract.md`](docs/04-api-contract.md)** — the FE/BE source of truth
- **[`docs/05-realtime-and-scale.md`](docs/05-realtime-and-scale.md)** — why the realtime layer is shaped this way
- **[`docs/10-admin-and-generation.md`](docs/10-admin-and-generation.md)** — admin, AI generation, simulated players

## Global rules (do not violate)

1. **The contract is the boundary.** Neither side invents fields. JSON is `snake_case`, IDs are
   UUIDv7. Frontend wire types are hand-maintained in `entities/session/types.ts`, mirroring
   [`docs/04`](docs/04-api-contract.md).
2. **Exactly-once scoring is a database constraint**, never application logic.
   `UNIQUE (participant_id, question_id)` plus `ON CONFLICT DO NOTHING`. Never introduce a
   check-then-insert — it races, and `test_concurrent_duplicate_submits` exists to prove it.
3. **The server owns the clock.** `question_started_at` is server-stamped and speed bonuses are
   measured from it. A client timestamp is never trusted (ADR-002). Countdowns are cosmetic.
4. **`correct_index` never leaves the server while a question is open.** It is absent from
   `QuestionPublic` *by construction* — do not add it and strip it later.
5. **Redis is derived state, never the source of truth** (ADR-004). Postgres holds scores; Redis
   mirrors them and rebuilds with one query. Write order is always Postgres first. Losing Redis
   must degrade, never corrupt.
6. **Publishing always goes through the bus** (ADR-005), even for same-instance delivery. No
   local shortcut — one code path for N=1 and N>1.
7. **Broadcasts are coalesced, not per-event** (ADR-006). A score change marks a session dirty;
   the flush loop sends at most one frame per session per tick. Never broadcast directly from
   the answer path.
8. **Leaderboard frames are full snapshots, never deltas.** Backpressure handling (drop the
   oldest queued frame) and at-most-once pub/sub are both *only* correct because of this. A
   delta frame would silently invalidate both.
9. **Code lives in its layer.** `routers → services → repositories → database`, one direction
   only. A router never writes SQL; a repository never decides anything; `realtime/` never
   imports `services/` (the hub gets a renderer injected at startup).
10. **One table per migration file**, timestamp-named, `op.*` builders only. Every migration has
    a real `downgrade()`.
11. **Enums are `String` + `CheckConstraint`**, never native PG enums — they are a migration trap.
12. **Every external dependency has an in-process implementation** (ADR-007). The app must run,
    and the suite must pass, with `REDIS_URL` empty.
13. **Tests are named for the AC they prove.** New behaviour gets an AC in
    [`docs/02`](docs/02-features.md) first, then a test named after it.
14. **Secrets are never printed or logged.** The whole env is one Secret Manager secret; host
    tokens are stored hashed; `setup-gcp.sh` writes generated credentials only into the secret.
15. **Optional features fail closed.** `ADMIN_PASSWORD` empty disables the admin API entirely;
    `GEMINI_API_KEY` empty disables generation. There is no default password to forget to
    change, and the test fixtures blank both so a suite cannot pass on local env.
16. **All model calls go through `app/providers/llm.py`** — LangChain structured output driven
    by a LangGraph graph. No raw REST to Gemini anywhere.
17. **Generated content is never trusted structurally.** The model returns the answer as TEXT;
    the server shuffles the options and computes the index. Position bias is impossible by
    construction, not discouraged by a prompt (docs/10 §3.2).
18. **Simulated players use the real scoring path.** No special-casing in `submit_answer` — if
    the bots are on the leaderboard, the leaderboard works.

> **Pillar specifics:** [`frontend/CLAUDE.md`](frontend/CLAUDE.md) — the client's own
> guardrails and its spec tier [`frontend/docs/`](frontend/docs/00-overview.md) (FE 00–11).

## Conventions

- Region `asia-southeast1`; resources named `quizrush-*`.
- Python: ruff, 100 columns, `from __future__ import annotations`.
- **Mermaid (strict — these break GitHub's renderer):** in `sequenceDiagram`, message text after
  the first `:` must not contain `;`, a second `:`, `{`/`}`, or `|`; `participant … as` labels
  must not contain `()`. In `flowchart`, quote any node label containing `/`.
- Docs are numbered zero-padded and sequential; cross-links are relative.

## When the code and the docs disagree

Fix both, in the same change. Doc drift is a correctness problem here, not a tidiness one —
[`docs/09`](docs/09-ai-collaboration.md) §5 lists the three places it already happened.
