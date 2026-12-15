# 04 — API contract

**This document is the source of truth for both sides of the wire.** The backend's Pydantic
schemas (`backend/app/schemas/`) and the frontend's TypeScript types
(`frontend/src/entities/*/types.ts`) both mirror it. Neither side invents a field.

- Base path: `/api/v1`
- JSON is `snake_case`. IDs are UUIDv7 strings. Timestamps are RFC 3339 UTC (`...Z`).
- Every error response has the same shape (§5).

---

## 1. REST

### 1.1 `POST /sessions` — create a session (host)

Creates a live session for an existing quiz and returns the **host token**, which is shown once
and never retrievable again.

```jsonc
// request
{ "quiz_id": "0199...", "max_participants": 500 }

// 201
{
  "session": {
    "id": "0199...",
    "quiz_id": "0199...",
    "quiz_title": "Everyday English — Vocabulary Sprint",
    "join_code": "DEMO01",
    "status": "lobby",
    "question_count": 10,
    "current_question_index": -1,
    "participant_count": 0
  },
  "host_token": "ht_...."        // store it; it is not recoverable
}
```

### 1.2 `POST /sessions/join` — join by code (learner)

```jsonc
// request
{ "join_code": "demo01", "display_name": "Alex" }   // code is case-insensitive

// 200
{
  "participant": { "id": "0199...", "display_name": "Alex", "score": 0, "correct_count": 0 },
  "participant_token": "pt_....",
  "session": { /* SessionPublic, as above */ },
  "question": null,                  // or QuestionPublic if the session is mid-question
  "leaderboard": { "version": 4, "entries": [ /* LeaderboardEntry[] */ ], "own": null }
}
```

**Errors:** `404 session_not_found` · `409 session_ended` · `409 name_taken` · `409 session_full`
· `422` on a malformed name.

**Re-joining.** Posting the same `display_name` to the same session returns `409 name_taken`.
To resume an existing participant, reconnect the WebSocket with the stored `participant_token`
— that is the resume path (F6), and it is why the token is worth persisting client-side.

### 1.3 `GET /sessions/{join_code}` — public session snapshot

Returns `SessionPublic`. Used by the client to render a lobby before the socket opens, and by
the host console to poll while it has no socket. `404 session_not_found`.

### 1.4 Host controls

All require `Authorization: Bearer <host_token>`. All return the updated `SessionPublic`.

| Endpoint | Effect |
|---|---|
| `POST /sessions/{id}/start` | `lobby → active`, opens question 0, stamps `question_started_at` |
| `POST /sessions/{id}/next` | Advances the index and re-stamps the start time. Past the last question, ends the session |
| `POST /sessions/{id}/end` | `→ ended`, final standings are broadcast |
| `GET /sessions/{id}/stats` | Per-question answer distribution for the question just closed |

**Errors:** `403 forbidden` (bad or missing host token) · `409 invalid_state` (e.g. `start` on an
already-active session).

### 1.5 `GET /sessions/{id}/leaderboard`

Non-realtime read of the standings — for a late-loading page, or a client whose socket is down.
Returns a `LeaderboardFrame` (§3.6). Query: `?limit=20`.

### 1.6 `GET /quizzes`

Lists available quizzes (`id`, `title`, `description`, `question_count`). Backs the host
console's quiz picker.

### 1.7 Health and metrics

| Endpoint | Returns |
|---|---|
| `GET /health` | `{"status":"ok"}` — liveness. Never touches a dependency |
| `GET /health/ready` | `{"status":"ok"\|"degraded","postgres":bool,"redis":bool}` — readiness. `503` when Postgres is down; Redis being down is `degraded`, not unready ([`05`](05-realtime-and-scale.md) §5.4) |
| `GET /metrics` | Prometheus text exposition ([`06`](06-observability.md)) |

---

## 2. WebSocket

**Endpoint:** `GET /api/v1/sessions/stream` (upgrade)

**Authentication rides in the first frame, never in the URL.** Query strings are written to
access logs and proxy logs; a token there is a token leaked. The browser cannot set headers on a
WebSocket handshake, so the first frame is the only correct place.

The socket is strictly: one `join` frame, then a bidirectional stream. A socket that sends
anything other than `join` first is closed with `1008`.

---

## 3. Client → server frames

### 3.1 `join` (required first frame)

```jsonc
{ "type": "join", "participant_token": "pt_...." }
```

A **host** sends `join_host` instead, on the same endpoint. A host has no participant row, no
score and no `answer` branch — see [`11`](11-host-and-player-roles.md) §2.

```jsonc
{ "type": "join_host", "join_code": "ABC123", "host_token": "ht_...." }
// an admin token also authorises it:
{ "type": "join_host", "join_code": "ABC123", "admin_token": "ad_...." }
```

Server replies with `joined` (§4.1), or `error` + close `1008` if the token is invalid,
expired, or refers to a participant whose session has ended.

### 3.2 `answer`

```jsonc
{
  "type": "answer",
  "question_id": "0199...",
  "choice_index": 2,
  "client_msg_id": "c-17"      // optional, echoed back so the client can correlate a retry
}
```

Replied to with `answer_result` (§4.4). Safe to retry: a resend returns the original stored
result, unchanged (F4 AC-3).

### 3.3 `ping`

```jsonc
{ "type": "ping" }
```

Optional client keep-alive. The server also pings every 30 s on its own.

---

## 4. Server → client frames

Every frame has a `type`. Unknown types must be **ignored, not treated as errors** — that is
what lets us add frames without breaking deployed clients.

### 4.1 `joined`

The full snapshot. Sent once per connection, immediately after a successful `join`. This is also
the resume payload (F6 AC-2) — reconnecting yields exactly this, so there is one code path for
first-connect and for resume.

```jsonc
{
  "type": "joined",
  "participant": { "id": "0199...", "display_name": "Alex", "score": 250, "correct_count": 2 },
  "session": { /* SessionPublic */ },
  "question": { /* QuestionPublic or null */ },
  "already_answered": true,            // has this participant answered the current question
  "current_answer": {                  // the STORED answer, so a reload restores the UI
    "question_id": "0199...",
    "choice_index": 2,
    "correct": true,
    "correct_index": 2,
    "points_awarded": 147,
    "is_late": false
  },
  "leaderboard": { /* LeaderboardFrame */ }
}
```

`current_answer` is `null` before answering. It exists because `already_answered` alone left a
reloaded page showing locked choices with no selection and no feedback — which reads as lost
data even though the row was in the database ([`11`](11-host-and-player-roles.md) §4).

### 4.1b `host_joined`

The host's opening snapshot. Same session state, **plus the answer key**, and no participant.

```jsonc
{
  "type": "host_joined",
  "session": { /* SessionPublic */ },
  "question": { /* QuestionAdminView — includes correct_index and explanation */ },
  "started_at": "2026-09-19T04:21:00.120Z",
  "deadline_at": "2026-09-19T04:21:20.120Z",
  "server_time": "2026-09-19T04:21:00.130Z",
  "leaderboard": { /* LeaderboardFrame */ }
}
```

### 4.2 `participant_joined` / `participant_left`

```jsonc
{ "type": "participant_joined", "participant_id": "0199...", "display_name": "Sam",
  "participant_count": 12 }
```

### 4.3 `question_started`

```jsonc
{
  "type": "question_started",
  "question": {
    "id": "0199...",
    "index": 3,
    "prompt": "Which word means 'to postpone'?",
    "choices": ["defer", "deter", "defy", "define"],
    "time_limit_seconds": 20
  },
  "started_at": "2026-09-19T04:21:00.120Z",
  "deadline_at": "2026-09-19T04:21:20.120Z",
  "server_time": "2026-09-19T04:21:00.130Z"       // lets the client correct for clock skew
}
```

**`correct_index` is absent by construction** — `QuestionPublic` does not contain the field, so
it cannot leak by accident. It arrives only in `question_ended`.

**Hosts receive a different variant of this frame**, whose `question` is a `QuestionAdminView`
carrying `correct_index` and `explanation`. One bus event carries both; the hub routes by
connection type, so the player frame above is untouched by construction
([`11`](11-host-and-player-roles.md) §3).

**Clock skew.** The client computes `offset = server_time - client_now` once per frame and
renders `deadline_at - offset`. The countdown is cosmetic either way: the server decides
lateness ([`01`](01-architecture.md) ADR-002).

### 4.4 `answer_result`

```jsonc
{
  "type": "answer_result",
  "question_id": "0199...",
  "choice_index": 2,
  "correct": true,
  "correct_index": 2,          // revealed for *this* participant, who has now committed
  "points_awarded": 137,
  "total_score": 387,
  "elapsed_ms": 5240,
  "is_late": false,
  "duplicate": false,          // true when this replays an earlier submission
  "client_msg_id": "c-17"
}
```

### 4.5 `question_ended`

```jsonc
{
  "type": "question_ended",
  "question_id": "0199...",
  "correct_index": 2,
  "explanation": "To defer is to postpone.",
  "distribution": [3, 1, 8, 2],       // answers per choice index
  "leaderboard": { /* LeaderboardFrame */ }
}
```

### 4.6 `leaderboard`

The workhorse frame. A **full snapshot, not a delta** — which is what makes dropping a queued
frame safe under backpressure (F7 AC-1).

```jsonc
{
  "type": "leaderboard",
  "version": 42,
  "participant_count": 128,
  "entries": [
    { "rank": 1, "participant_id": "0199...", "display_name": "Sam",  "score": 892, "correct_count": 6 },
    { "rank": 2, "participant_id": "0199...", "display_name": "Alex", "score": 774, "correct_count": 5 }
  ],
  "own": { "rank": 47, "participant_id": "0199...", "display_name": "Kim", "score": 250, "correct_count": 2 }
}
```

- `entries` is the top `N` (default 20).
- `own` is the receiving participant's row when they are **outside** the top N, otherwise `null`
  (F5 AC-5). Because `own` differs per recipient, the server renders the entries once per
  session per tick and attaches `own` per socket — one sort, N cheap attachments.
- `version` is monotonic per session. **A client must ignore any frame whose `version` is ≤ the
  last rendered version** (F5 AC-4); out-of-order arrival is possible across a reconnect.

### 4.7 `session_ended`

```jsonc
{ "type": "session_ended", "final_leaderboard": { /* LeaderboardFrame, full, not top-N */ } }
```

### 4.8 `ping`

```jsonc
{ "type": "ping", "server_time": "2026-09-19T04:21:00.130Z" }
```

Sent on a 30 s idle timer. Keeps intermediary proxies from reaping the connection and gives the
client a liveness signal.

### 4.9 `error`

```jsonc
{ "type": "error", "code": "question_not_active",
  "message": "That question is not currently open." }
```

Non-fatal errors (a late answer, a stale question) leave the socket open. Fatal ones
(`unauthenticated`) are followed by close code `1008`.

---

## 5. Errors

Every REST error shares one envelope — the same shape used by the other services in this stack,
so one client-side handler covers all of them:

```jsonc
{
  "error": {
    "code": "name_taken",
    "message": "That name is already in use in this session.",
    "details": null,
    "request_id": "01996f2a-...."
  }
}
```

| Code | HTTP | Meaning |
|---|---|---|
| `session_not_found` | 404 | No live session for that code or id |
| `session_ended` | 409 | The session is over |
| `session_full` | 409 | At `max_participants` |
| `name_taken` | 409 | Display name is in use in this session |
| `invalid_state` | 409 | The lifecycle transition is not legal from here |
| `question_not_active` | 409 | The answer is for a question that is not currently open |
| `forbidden` | 403 | Missing or invalid host token |
| `unauthenticated` | 401 | Missing or invalid participant token |
| `validation_error` | 422 | Schema violation; `details` carries the field errors |
| `rate_limited` | 429 | Too many frames from one connection ([`05`](05-realtime-and-scale.md) §5.5) |
| `internal_error` | 500 | Unexpected. `message` is generic; `request_id` is the handle for the logs |

`request_id` comes from the `X-Request-ID` header if the client supplies one, otherwise it is
generated. It is returned on every response and attached to every log line (F8 AC-2).

---

## 6. Tokens

| Token | Shape | Lifetime | Carries |
|---|---|---|---|
| `participant_token` | `pt_` + base64url(payload) + `.` + HMAC-SHA256 | 6 h | `participant_id`, `session_id` |
| `host_token` | `ht_` + 32 random bytes, base64url | Session lifetime | Nothing — it is opaque, compared against `host_token_hash` |

Both are signed or hashed with `APP_SECRET`. They are deliberately **not** JWTs: there is no
third party to federate with, and a 40-line HMAC token has no algorithm-confusion surface. The
boundary is a real one — `app/core/security.py` is the only module that mints or verifies
credentials, so introducing a real identity provider is a change to that one file
([`00`](00-overview.md) §1.2).
