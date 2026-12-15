# FE 07 — The host screen

`/host`, `/host/:code` — `pages/HostPickerPage.tsx`, `pages/HostPage.tsx`,
`features/host/useHostSession.ts`.

The presenter's view: the shared display with the join code and the question, while players have
the answer buttons on their own devices.

---

## 1. A host is not a player

Enforced by the server, reflected here. A host connection has no participant row, no score, and
no `answer` branch in the frame loop
([root `11`](../../docs/11-host-and-player-roles.md) §2).

So this screen does not hide an answer button — there is nothing to hide. The lobby says so
outright: *"You're the host — you won't be playing."*

---

## 2. What it shows

| Session state | Content |
|---|---|
| **Lobby** | The join code at `text-6xl`, a copyable `/play/:code` link, players arriving live, **Start quiz** |
| **Active** | The question **with the answer marked**, countdown, per-option answer counts once revealed, **Next** / **End now**, the live leaderboard |
| **Ended** | Final standings, back to admin |

The join code moves to a small side card once the quiz starts — still visible for latecomers,
no longer the loud element.

---

## 3. The answer key, without leaking it

The host sees `correct_index` the whole time. Players must not.

One bus event carries two frames; the hub routes by connection type, and the player's frame is
built from a type that **has no such field**. The host UI consumes `QuestionAdminView`, the
player UI consumes `QuestionPublic`, and TypeScript keeps them apart
([`05`](05-api-and-realtime-client.md) §1.1).

---

## 4. It is a socket, not a poller

The host screen holds a WebSocket, so players appear, scores move and questions advance without
a refresh. (The *admin* console polls instead — it is a management screen where a second of lag
costs nothing, and a socket there would mean adding an admin role to the participant protocol.)

Two credentials open it, the same two that authorise the lifecycle endpoints:

| Credential | Where from | Scope |
|---|---|---|
| `host_token` | Shown once at session creation, kept in `sessionStorage` | That session |
| `admin_token` | Admin sign-in | Any session |

Neither present → the screen says so and offers admin sign-in or joining as a player, rather
than failing obscurely.

---

## 5. Stale sessions are detected

An earlier version stored the host session and never re-checked it, so after a quiz finished the
console kept showing a dead join code behind controls that all failed. `GET /sessions/{code}`
resolves only *live* sessions, so a 404 is the signal — the screen now says the session finished
and offers to create a new one
([root `11`](../../docs/11-host-and-player-roles.md) §5.3).

---

## 6. Acceptance criteria

| # | Criterion | Verified by |
|---|---|---|
| AC-1 | A host token or admin token opens the screen; neither is refused with a way forward | `test_host_stream.py::test_host_connects_with_the_host_token` |
| AC-2 | The host sees the answer key; players never do | `::test_host_receives_the_answer_key_and_players_do_not` |
| AC-3 | The host cannot answer and is not a participant | `::test_host_cannot_answer` |
| AC-4 | Players appear in the lobby live | `::test_host_sees_the_leaderboard_update_live` |
| AC-5 | The leaderboard updates without a refresh | `::test_host_sees_the_leaderboard_update_live` |
| AC-6 | Hosts are excluded from the player count | `::test_hosts_are_not_counted_as_players` |
| AC-7 | An ended or unknown session is reported clearly | `::test_host_on_unknown_code`, `test_admin.py::test_starting_an_ended_session_says_ended` |
| AC-8 | The player link is copyable | Manual |
