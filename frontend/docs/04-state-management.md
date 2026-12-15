# FE 04 — State management

**Two homes, never mixed** (ADR-F2). The rule is one question: *did you ask for it, or did it
arrive?*

| Origin | Home | Example |
|---|---|---|
| You asked (HTTP) | **TanStack Query** | The quiz list, a cold leaderboard |
| It arrived (WebSocket) | **Zustand** | Scores, standings, the open question |
| Only this component cares | `useState` | A form field, an open/closed panel |
| Survives a reload, not a tab close | `sessionStorage` | Tokens (ADR-F4) |

Why not one tool for both: a request cache is keyed by *what you asked for*, and there is no
query key for "the server decided to tell you something". Forcing pushed state through Query
means inventing fake keys and calling `setQueryData` from a socket handler — a cache lying about
being a cache. Conversely, using Zustand for the quiz list would mean hand-writing the loading,
error and retry states that Query already provides.

---

## 1. The player store — `store/quizStore.ts`

One Zustand store, fed exclusively by `applyFrame(frame)`. The socket handler calls it; nothing
else writes.

```ts
interface QuizState {
  connection: ConnectionState;
  session, participant, question;
  deadlineAt, clockSkewMs;          // for the cosmetic countdown
  leaderboard, ownEntry;
  answered, feedback, reveal;
  finished, finalLeaderboard, error;
  lastVersion: number;              // the staleness guard
}
```

Two properties are load-bearing:

**It holds no rules.** `applyFrame` is a switch that copies server values into state. There is
no branch that computes a score or decides correctness.

**It is the whole session.** A `joined` frame repopulates every field, which is why a reconnect
needs no reconciliation: the client throws its state away and takes the server's
([`05`](05-api-and-realtime-client.md) §3).

### 1.1 The staleness guard

```ts
function applyLeaderboard(set, get, frame) {
  if (frame.version <= get().lastVersion) return;   // discard a stale snapshot
  set({ leaderboard: frame, ownEntry: frame.own, lastVersion: frame.version });
}
```

Frames can arrive out of order across a reconnect. Rendering an older snapshot after a newer one
makes ranks visibly jump backwards, which reads as a bug even though the data is merely late.
The server's monotonic `version` is what makes the check possible (root F5 AC-4).

### 1.2 Restoring on reload

The `joined` case reconstructs `feedback` from `current_answer`. Without it, a refresh mid-question
left the choices locked with nothing selected and no explanation — the answer was in the database
the whole time, it simply was not in the snapshot
([root `11`](../../docs/11-host-and-player-roles.md) §4).

---

## 2. The host state — `features/host/useHostSession.ts`

A `useState` reducer rather than a Zustand store: it is scoped to one screen and dies with it.

**Its updater is pure**, and that is a correctness requirement rather than style. The version
guard first lived in a `useRef` mutated inside `setState`:

```ts
// WRONG — and it silently broke the host screen
setState((prev) => {
  if (f.version <= versionRef.current) return prev;
  versionRef.current = f.version;        // mutation inside the updater
  return { ...prev, leaderboard: f };
});
```

React StrictMode double-invokes updaters precisely to surface this. The first pass wrote the ref
and returned new state; the second pass saw its own write, failed the check, and returned `prev`
— so every leaderboard update was dropped and the host sat on its empty opening snapshot. The
version now lives in state.

The player store was never affected: Zustand does not double-invoke.

---

## 3. Server-cache state — TanStack Query

Used for the quiz list and admin reads.

```ts
{ retry: 1, refetchOnWindowFocus: false, staleTime: 5_000 }
```

Deliberately unaggressive: live state arrives over the socket, so these reads exist for cold
loads. Refetching on focus would add traffic and change nothing on screen.

The admin console **polls** (`SessionManager`, 1.5 s) rather than holding a socket. It is one
screen on one laptop, and giving it a socket would mean adding an admin role to the participant
protocol — complicating the stream every learner uses in order to serve one person. The *host*
screen does hold a socket, because it is a live presenter view where latency is visible.

---

## 4. Persisted state

| Key | Home | Lifetime |
|---|---|---|
| `quizrush.participant_token` | `sessionStorage` | Tab |
| `quizrush.host` | `sessionStorage` | Tab |
| `quizrush.admin_token` | `sessionStorage` | Tab |

All three are bearer credentials, so `sessionStorage` over `localStorage` is a security choice as
much as an ergonomic one (ADR-F4). Every access is wrapped:

```ts
export function loadParticipantToken(): string | null {
  try { return sessionStorage.getItem(TOKEN_KEY); } catch { return null; }
}
```

Private mode and disabled storage throw on access. A storage failure must cost you a reload's
worth of continuity, never the session.
