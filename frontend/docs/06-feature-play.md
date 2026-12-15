# FE 06 — The player screen

`/`, `/join/:code`, `/play/:code` — `pages/JoinPage.tsx`, `pages/PlayPage.tsx`,
`features/play/useQuizSession.ts`.

---

## 1. Flow

```mermaid
flowchart LR
    J["/join/:code<br/>code + name"] -->|"POST /sessions/join"| T["token stored"]
    T --> P["/play/:code"]
    P --> L["Lobby<br/>waiting for the host"]
    L -->|"question_started"| Q["Question"]
    Q -->|"tap an option"| A["Answered<br/>locked + feedback"]
    A -->|"question_started"| Q
    A -->|"session_ended"| F["Final standings"]
```

Joining is REST, not a socket frame. The four failure modes — unknown code, ended session,
duplicate name, session full — are ordinary HTTP errors with distinct codes, where a socket
could only close with an opaque number
([root ADR-001](../../docs/01-architecture.md#adr-001-join-over-rest-stream-over-websocket)).

---

## 2. States

| State | Condition | Shows |
|---|---|---|
| **Lobby** | no open question, not finished | "You're in!", live player count, the leaderboard filling as people arrive |
| **Question** | `question` set, `answered === false` | Prompt, options, countdown bar |
| **Answered** | `answered === true` | Choices locked, your pick highlighted, result banner, points |
| **Revealed** | `reveal` for this question | Correct option in mint, explanation |
| **Finished** | `finished` | Final standings, your rank, "Leave quiz" |

---

## 3. Details that matter

### 3.1 The countdown is cosmetic

A progress bar plus seconds, anchored to `deadline_at` and corrected for clock skew. It turns
coral under 5 s. It decides nothing — a late answer is late because the server says so
([`05`](05-api-and-realtime-client.md) §5).

### 3.2 Answering locks immediately, scores never optimistically

```ts
markAnswered();                       // a UI fact the client can know
socket.send({ type: "answer", ... }); // the score is the server's to decide
```

Locking instantly makes the tap feel responsive. Predicting the points would risk showing a
number the server then contradicts, and correcting a score downward in front of someone is worse
than a 100 ms wait (ADR-F3).

### 3.3 A duplicate answer is explained, not hidden

`answer_result` carries `duplicate: true` when it replays a stored submission, and the UI says
so: *"You'd already answered — showing your original result."*

This exists because of real confusion: a frantic double-tap looks like it did nothing. Saying
what happened is better than silence, and it also surfaces the exactly-once guarantee to the
person it protects.

### 3.4 Reload restores everything

A refresh is a reconnect with the stored token, and `joined` carries `current_answer` — so the
selection, correctness, points and score all come back. Without that field the screen showed
locked choices with nothing selected, which reads as lost data
([root `11`](../../docs/11-host-and-player-roles.md) §4).

### 3.5 Reconnecting is stated plainly

`ConnectionPill` shows `reconnecting`, and a banner says *"Connection dropped — reconnecting.
Your score is safe."* A dropped socket is a normal event on mobile; the copy tells the truth and
removes the fear rather than hiding the state.

### 3.6 The leaderboard always mentions you

The top 20 plus — when you are outside it — your own row under a divider, from the server's
`own` field. In a 300-person session most players are never in the top 20, and a leaderboard
that never mentions you is demotivating (root F5 AC-5).

---

## 4. Acceptance criteria

| # | Criterion | Verified by |
|---|---|---|
| AC-1 | A valid code and name joins and lands on `/play/:code` | `test_session_flow.py::test_join_by_code` + browser check |
| AC-2 | Each join error shows specific, actionable copy | `MESSAGES` map; server codes in `test_session_flow.py` |
| AC-3 | Players already in the lobby see a new joiner without acting | `test_host_stream.py::test_new_player_appears_on_an_existing_player_leaderboard` |
| AC-4 | Tapping an option locks the choices immediately | Manual; `markAnswered()` before send |
| AC-5 | The score shown always equals the server's `total_score` | `test_ws.py::test_answer_updates_score` |
| AC-6 | A duplicate submission is labelled, not silently ignored | `test_ws.py::test_duplicate_answer_over_wire` |
| AC-7 | A reload restores selection, feedback and score | `test_host_stream.py::test_answer_survives_a_reload` |
| AC-8 | `correct_index` is never present while a question is open | `test_ws.py::test_question_started_never_leaks_the_answer` |
| AC-9 | Connection state is always visible | `ConnectionPill`, `role="status"` |
| AC-10 | Opening `/play/:code` without joining redirects to `/join/:code` | Manual |
