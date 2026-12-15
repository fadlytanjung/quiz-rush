# 03 — Data model

Postgres 16. IDs are **UUIDv7** (`app/core/ids.py::uuid7`) — time-ordered, so primary-key inserts
stay append-friendly and index pages do not fragment the way UUIDv4 causes.

Conventions carried from the other services in this stack:
- JSON is `snake_case`; column names match the wire field names wherever a column is exposed.
- Enums are `String` + `CheckConstraint`, never native Postgres enums — native enums require a
  migration to add a value and are a well-known upgrade trap.
- **One table per migration file**, timestamp-named, `op.*` builders only (no raw SQL).
- Every timestamp is `TIMESTAMPTZ`, stored UTC, defaulted server-side with `now()`.

---

## 1. Entity relationships

```mermaid
erDiagram
    QUIZZES ||--o{ QUESTIONS : contains
    QUIZZES ||--o{ QUIZ_SESSIONS : "is run as"
    QUIZ_SESSIONS ||--o{ PARTICIPANTS : hosts
    PARTICIPANTS ||--o{ ANSWERS : submits
    QUESTIONS ||--o{ ANSWERS : "is answered by"

    QUIZZES {
        uuid id PK
        string title
        int base_points
        int speed_bonus_max
        timestamptz created_at
    }
    QUESTIONS {
        uuid id PK
        uuid quiz_id FK
        int position
        string prompt
        jsonb choices
        int correct_index
        int time_limit_seconds
    }
    QUIZ_SESSIONS {
        uuid id PK
        uuid quiz_id FK
        string join_code UK
        string status
        int current_question_index
        timestamptz question_started_at
        string host_token_hash
        int max_participants
    }
    PARTICIPANTS {
        uuid id PK
        uuid session_id FK
        string display_name
        int score
        int correct_count
        timestamptz last_scored_at
        timestamptz joined_at
    }
    ANSWERS {
        uuid id PK
        uuid participant_id FK
        uuid question_id FK
        uuid session_id FK
        int choice_index
        bool is_correct
        int points_awarded
        int elapsed_ms
        bool is_late
    }
```

---

## 2. Tables

### 2.1 `quizzes`

The reusable content. A quiz is authored once and run many times.

| Column | Type | Notes |
|---|---|---|
| `id` | `uuid` PK | UUIDv7 |
| `title` | `text` NOT NULL | |
| `description` | `text` NULL | |
| `base_points` | `int` NOT NULL DEFAULT 100 | Per-quiz so a "speed round" can be tuned without code |
| `speed_bonus_max` | `int` NOT NULL DEFAULT 50 | |
| `created_at` | `timestamptz` NOT NULL DEFAULT now() | |

Scoring parameters live on the quiz rather than in config because they are content decisions,
and because a session must score consistently even if the server's defaults change mid-run.

### 2.2 `questions`

| Column | Type | Notes |
|---|---|---|
| `id` | `uuid` PK | |
| `quiz_id` | `uuid` FK → `quizzes.id` ON DELETE CASCADE | |
| `position` | `int` NOT NULL | 0-based order within the quiz |
| `prompt` | `text` NOT NULL | |
| `choices` | `jsonb` NOT NULL | Array of strings, 2–6 entries |
| `correct_index` | `int` NOT NULL | Index into `choices`. **Never leaves the server** until the question closes |
| `time_limit_seconds` | `int` NOT NULL DEFAULT 20 | |
| `explanation` | `text` NULL | Shown after the question closes |

**Constraints**
- `UNIQUE (quiz_id, position)` — deterministic order, no ambiguity about "the next question".
- `CHECK (jsonb_array_length(choices) BETWEEN 2 AND 6)`
- `CHECK (correct_index >= 0 AND correct_index < jsonb_array_length(choices))` — the schema
  itself makes an out-of-range key impossible; the scorer never has to defend against it.

**Why `jsonb` for choices** rather than a `question_options` table: options are always read as a
unit, never queried individually, and never joined. A child table would buy nothing and cost a
join on the hot path.

### 2.3 `quiz_sessions`

One live run of a quiz.

| Column | Type | Notes |
|---|---|---|
| `id` | `uuid` PK | |
| `quiz_id` | `uuid` FK → `quizzes.id` | |
| `join_code` | `text` NOT NULL | 6 chars, uppercase, unambiguous alphabet |
| `status` | `text` NOT NULL DEFAULT `'lobby'` | `lobby` / `active` / `ended` |
| `current_question_index` | `int` NOT NULL DEFAULT -1 | -1 = not started |
| `question_started_at` | `timestamptz` NULL | **Server-stamped.** The origin for every speed bonus |
| `host_token_hash` | `text` NOT NULL | SHA-256 of the host token; the token itself is returned once, at creation |
| `max_participants` | `int` NOT NULL DEFAULT 500 | Admission control, see [`05`](05-realtime-and-scale.md) §6.1 |
| `created_at` / `started_at` / `ended_at` | `timestamptz` | |

**Constraints and indexes**
- `CHECK (status IN ('lobby','active','ended'))`
- **`CREATE UNIQUE INDEX ... ON quiz_sessions (join_code) WHERE status <> 'ended'`** — a partial
  unique index. Codes are unique among *live* sessions, and an ended session releases its code
  back into circulation. A plain unique constraint would exhaust a 6-character space over time.
- `INDEX (status)` for the "list open sessions" query.

**Why the host token is hashed:** it is a bearer credential. Storing the hash means a database
dump does not hand over control of every live session.

### 2.4 `participants`

| Column | Type | Notes |
|---|---|---|
| `id` | `uuid` PK | |
| `session_id` | `uuid` FK → `quiz_sessions.id` ON DELETE CASCADE | |
| `display_name` | `text` NOT NULL | 1–24 chars |
| `score` | `int` NOT NULL DEFAULT 0 | **Durable truth.** Redis mirrors this |
| `correct_count` | `int` NOT NULL DEFAULT 0 | |
| `answered_count` | `int` NOT NULL DEFAULT 0 | |
| `last_scored_at` | `timestamptz` NULL | The tie-break key |
| `joined_at` | `timestamptz` NOT NULL DEFAULT now() | |
| `last_seen_at` | `timestamptz` NOT NULL DEFAULT now() | Updated on connect and on each answer |

**Constraints and indexes**
- `UNIQUE (session_id, lower(display_name))` — names are unique per session,
  case-insensitively, so "alex" and "Alex" cannot both appear. Enforced as a functional unique
  index.
- `INDEX (session_id, score DESC, last_scored_at ASC)` — the covering index for the Postgres
  leaderboard path, which is both the Redis-rebuild source and the degraded-mode fallback.

### 2.5 `answers`

The append-only record of what happened. This is the audit log that makes any score
reconstructible.

| Column | Type | Notes |
|---|---|---|
| `id` | `uuid` PK | |
| `session_id` | `uuid` FK → `quiz_sessions.id` ON DELETE CASCADE | Denormalised from the participant so session-wide analytics need no join |
| `participant_id` | `uuid` FK → `participants.id` ON DELETE CASCADE | |
| `question_id` | `uuid` FK → `questions.id` | |
| `choice_index` | `int` NOT NULL | |
| `is_correct` | `bool` NOT NULL | |
| `points_awarded` | `int` NOT NULL | |
| `elapsed_ms` | `int` NOT NULL | Server receipt minus `question_started_at` |
| `is_late` | `bool` NOT NULL DEFAULT false | Arrived after the deadline → scored 0 |
| `created_at` | `timestamptz` NOT NULL DEFAULT now() | |

**The load-bearing constraint**

```sql
ALTER TABLE answers ADD CONSTRAINT uq_answers_participant_question
  UNIQUE (participant_id, question_id);
```

This single line is the entire exactly-once guarantee (F4 AC-3, AC-4). The service layer does
**not** do "SELECT then INSERT" — that races, and two retries from one flaky phone would both
find nothing and both insert. It inserts with `ON CONFLICT DO NOTHING ... RETURNING`; the loser
gets an empty result, reads the stored row, and replays it. Two concurrent submissions therefore
produce exactly one row and two identical responses.

**Why `ON CONFLICT` rather than catching `IntegrityError`:** a raised integrity error aborts the
whole transaction, which would take the participant-total update down with it. Handling the
conflict inside the statement keeps the transaction alive, so the duplicate path stays a normal
read rather than a recovery.

**Index:** `(session_id, question_id)` for per-question analytics ("how many picked each
option"), which the host console shows after a question closes.

---

## 3. Invariants

These hold at every commit boundary and are asserted in tests:

1. `participants.score = SUM(answers.points_awarded WHERE participant_id = p.id)` — F4 AC-7.
   The score column is a maintained aggregate, written in the **same transaction** as the answer
   row, so it can never drift.
2. `participants.correct_count = COUNT(answers WHERE is_correct)`.
3. An answer exists only for a question belonging to that session's quiz.
4. `question_started_at IS NOT NULL` whenever `status = 'active'`.
5. `current_question_index = -1` whenever `status = 'lobby'`.
6. The Redis ZSET for a session, when rebuilt from Postgres, produces byte-identical ordering
   — F5 AC-6.

**Why keep a maintained `score` column** rather than aggregating on read: the leaderboard is
read far more often than it is written, and the rebuild path
(`SELECT id, score FROM participants WHERE session_id = ?`) has to be one fast query. The
consistency risk is removed by writing both rows in one transaction.

---

## 4. Migrations

```
migrations/versions/
  20260918_0001_create_quizzes.py
  20260918_0002_create_questions.py
  20260918_0003_create_quiz_sessions.py
  20260918_0004_create_participants.py
  20260918_0005_create_answers.py
```

One table per file, in dependency order. Every file has a real `downgrade()`. Run with
`make migrate`; create with `make revision m="..."`.

---

## 5. Retention

Out of scope to implement, but the design accounts for it: `answers` is the only table that
grows without bound, and it partitions cleanly by `session_id`. The intended policy is to drop
sessions ended more than 90 days ago; the `ON DELETE CASCADE` chain from `quiz_sessions` means
that is a single `DELETE`, not a cleanup job.
