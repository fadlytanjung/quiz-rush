# 11 — Host and player roles

The session model, stated plainly: **a host runs the quiz, players play it, and nobody does
both.** This document covers the role split, the URL scheme, and four bugs that reaching this
model exposed.

The shape is the familiar one from Kahoot: the host's screen is the shared display with the
join code and the question; players have the answer buttons on their own devices.

---

## 1. URLs carry the session

| Route | Who | What |
|---|---|---|
| `/` | Player | Join form — type a code and a name |
| `/join/:code` | Player | Same form, code prefilled. **The shareable link** |
| `/play/:code` | Player | The game. Reload-safe |
| `/host` | Host | Pick a quiz, create a session |
| `/host/:code` | Host | The presenter screen |
| `/admin` | Admin | Quizzes, generation, sessions, test players ([`10`](10-admin-and-generation.md)) |

Putting the code in the path is not cosmetic. It makes a session **linkable** — a host can paste
`/join/ABC123` into a chat and a player only types their name — and it makes a reload land back
in the same session instead of a blank home page. Opening `/play/:code` without having joined
redirects to `/join/:code` rather than to `/`, so the code is never lost.

---

## 2. A host is not a player

A host connects to the **same** WebSocket endpoint with a different first frame:

```jsonc
{ "type": "join_host", "join_code": "ABC123", "host_token": "ht_..." }
// or, for an admin who can drive any session:
{ "type": "join_host", "join_code": "ABC123", "admin_token": "ad_..." }
```

What that connection is:

- **No participant.** `Connection.participant_id` is `None`. There is no row in `participants`,
  no score, and no leaderboard entry.
- **No way to answer.** The host frame loop has no `answer` branch — an `answer` frame is
  ignored, because there is no participant it could belong to. This is a property of the
  protocol, not of a hidden button (`test_host_cannot_answer`).
- **Not counted as a player.** `Hub.player_count()` excludes hosts and de-duplicates a
  participant's multiple tabs; only `room_size()` counts raw connections.
- **Authenticated by the same two credentials** that authorise the lifecycle endpoints — the
  session's host token or an admin token. There is no third way to become a host, and a
  participant token presented as a host token is rejected
  (`test_host_stream_rejects_a_participant_token`).

**Why one endpoint.** A separate `/host/stream` would duplicate the room registry, the
backpressure handling and the frame protocol to serve one viewer per session. A host is just a
connection that cannot answer, so it belongs in the same room as everyone else.

### 2.1 What the host screen shows

Lobby: the join code at display size, the shareable link, players arriving live, and **Start**.
Running: the current question with the answer marked, the timer, the live leaderboard, and
**Next** / **End**. Ended: final standings.

---

## 3. One event, two audiences

The host sees the answer key while a question is open. Players must not.

Rather than stripping a field on the way out — which works until someone forgets — the service
publishes **both** variants on one bus event:

```python
await self.bus.publish({
    "type": BusEventType.QUESTION_STARTED,
    "session_id": ...,
    "frame":      protocol.question_started(question_public, ...),       # no answer key
    "host_frame": protocol.question_started_host(question_admin, ...),   # with answer key
})
```

`Hub.broadcast(..., host_frame=...)` delivers `host_frame` to connections flagged `is_host` and
`frame` to everyone else. The player frame is built from `QuestionPublic`, which **has no
`correct_index` field at all**, so it cannot carry the key even by mistake
(`test_host_receives_the_answer_key_and_players_do_not`).

---

## 4. A reload must not look like data loss

**Reported:** *"after clicked answer and reload the page, data was reset."*

The data was never lost — the score and the answer row were in Postgres throughout. What was
missing was in the **contract**: `joined` said `already_answered: true` but never said *what* was
answered. So after a refresh the choices were locked with nothing selected and no feedback, which
reads exactly like a lost answer.

`joined` now carries the stored answer:

```jsonc
"current_answer": {
  "question_id": "0199...",
  "choice_index": 0,
  "correct": true,
  "correct_index": 0,
  "points_awarded": 142,
  "is_late": false
}
```

A reload is just a reconnect with the stored participant token, so the fix needed no new
endpoint — only the resume payload telling the whole truth
(`test_answer_survives_a_reload`).

**What lives where**, since the report was about persistence:

| State | Home | Survives |
|---|---|---|
| Participants, scores, answers, sessions | **Postgres** | Everything |
| Leaderboard ordering | Redis, derived from Postgres | Rebuilt on loss (ADR-004) |
| Participant token | `sessionStorage` | Reload; not tab close |
| UI state (feedback, selection) | React, rebuilt from `joined` | Reload |

`sessionStorage` rather than `localStorage` is deliberate: it scopes the identity to the tab, so
two tabs in one browser are two different players. That is what makes testing with two names in
one browser work at all.

---

## 5. The bugs this exposed

Four reports, four root causes. Each has a regression test named for the failure.

### 5.1 A new player did not appear until something else happened

**Reported:** *"raju doesn't appear until sarah clicks something."*

`Hub.handle_bus_event` marked a session dirty for `question_started`, `question_ended` and
`session_ended` — but **not** `participant_joined`. So the join was announced (the participant
count rose) while the leaderboard was never re-rendered. The new player appeared only when some
*other* event happened to dirty the session.

`PARTICIPANT_JOINED` and `PARTICIPANT_LEFT` now mark the session dirty too. The coalescing loop
does the rest, so a crowd arriving at once still produces one broadcast per tick.
(`test_new_player_appears_on_an_existing_player_leaderboard`)

### 5.2 An ended session said "already started"

`start` collapsed *ended* and *active* into one `invalid_state`, so a host whose quiz had
finished was told it had "already started" and went looking for a Stop button that does not
exist. Now a distinct `session_ended`. (`test_starting_an_ended_session_says_ended`)

### 5.3 The host console kept a dead session forever

It never re-checked whether its stored session was still live, so it displayed a stale join code
behind controls that all failed. `GET /sessions/{code}` resolves only *live* sessions, so a 404
is the signal — the console now detects it and offers the one action that helps.

### 5.4 The host's leaderboard never updated — a React bug, not a server one

The host screen sat on its empty opening snapshot while the server was demonstrably sending
correct frames (verified by connecting a raw socket and watching them arrive).

The cause was in the client: the state updater **mutated a ref inside `setState`**.

```ts
// wrong — impure updater
setState((prev) => {
  if (f.version <= versionRef.current) return prev;
  versionRef.current = f.version;   // mutation inside the updater
  return { ...prev, leaderboard: f };
});
```

React StrictMode double-invokes updaters precisely to surface this. The first pass wrote the ref
and returned new state; the second pass saw its own write, failed the `version <= last` check,
and returned `prev` — silently discarding every update.

The version now lives in state, so the updater is pure. Worth noting the player store was never
affected: it uses Zustand, which does not double-invoke.

### 5.5 Unscored players were ordered arbitrarily

Every player who had not yet scored got the session start as their tie-break, so all their
composite scores were identical and Redis fell back to ordering by member id — the lobby listed
people in a random order. The tie-break now falls back to `joined_at`, so the lobby reflects
arrival order. (`test_lobby_orders_players_by_arrival`)

---

## 6. F13 — acceptance criteria

| # | Criterion | Test |
|---|---|---|
| AC-1 | A host connects with a host token and receives a `host_joined` snapshot | `test_host_connects_with_the_host_token` |
| AC-2 | An admin token also authorises a host connection | covered by the admin console using it |
| AC-3 | A bad token, or a participant token, is rejected | `test_host_stream_rejects_a_bad_token`, `::_a_participant_token` |
| AC-4 | The host receives the answer key; players do not | `test_host_receives_the_answer_key_and_players_do_not` |
| AC-5 | The host cannot answer, and is not a participant | `test_host_cannot_answer` |
| AC-6 | Hosts are excluded from the player count | `test_hosts_are_not_counted_as_players` |
| AC-7 | The host's leaderboard updates live, unprompted | `test_host_sees_the_leaderboard_update_live` |
| AC-8 | A new player appears for everyone already connected | `test_new_player_appears_on_an_existing_player_leaderboard` |
| AC-9 | A reload restores the stored answer and score | `test_answer_survives_a_reload` |
| AC-10 | The lobby lists players in arrival order | `test_lobby_orders_players_by_arrival` |

---

## 7. Running it

```bash
make dev
```

1. **Host** — `/admin` → launch a quiz → **Open host view**, or `/host` → pick a quiz.
2. **Share** the code (or the `/join/:code` link).
3. **Players** join on their own devices and wait in the lobby.
4. The host presses **Start**, then **Next** between questions.

To try it in one browser, open the player tabs as separate tabs — `sessionStorage` scopes each
identity to its tab. Or skip the second device entirely and add simulated players from the admin
console ([`10`](10-admin-and-generation.md) §4).
