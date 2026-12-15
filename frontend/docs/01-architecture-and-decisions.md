# FE 01 — Architecture and decisions

---

## 1. Layering

Feature-Sliced Design, with dependencies pointing **one way**:

```mermaid
flowchart TD
    P["pages/<br/>route-level screens"] --> F["features/<br/>play · host · admin · leaderboard"]
    P --> SH["shared/<br/>api client · socket · ui primitives"]
    F --> E["entities/<br/>wire types"]
    F --> ST["store/<br/>Zustand: socket-fed live state"]
    F --> SH
    ST --> E
    SH --> E
```

| Layer | Holds | Never |
|---|---|---|
| `pages/` | One component per route. Composes features, owns nothing | Business logic, fetching |
| `features/` | A capability: the play loop, the host view, an admin panel | Import another feature |
| `entities/` | Wire types mirroring the contract. **Types only** | Contain behaviour |
| `shared/` | The REST client, the socket, UI primitives | Know about features |
| `store/` | Zustand stores fed by the socket | Contain rules |

**No cross-feature imports.** If `features/host` needs something from `features/play`, that
something belongs in `shared/` or `entities/`. The one shared piece today is
`features/leaderboard/Leaderboard.tsx`, used by all three surfaces — it is a feature rather than
a shared primitive because it is domain-aware (ranks, medals, "you"), and both the host and admin
screens import it. That is the single tolerated exception, and it is one-directional.

---

## 2. Decisions

#### ADR-F1: The client decides nothing
Scores, ranks, correctness, lateness and lifecycle come from the server and are rendered as
received.
**Why.** Any client-side recomputation eventually disagrees with the server, and in a
competitive product disagreement about the score destroys trust.
**Cost.** A round trip before feedback appears. Under 200 ms locally and in-region; worth it.

#### ADR-F2: Two state homes, never mixed
**Server-cache state → TanStack Query.** Socket-pushed state → **Zustand**.
**Why.** A request cache is the wrong shape for data that arrives unbidden: there is no query
key for "the server decided to tell you something". Conversely, the quiz list and a cold
leaderboard are ordinary reads where caching and retry earn their keep.
**Rule.** If it arrives over the socket it lives in a Zustand store; if you asked for it over
HTTP it lives in Query. Nothing lives in both. See [`04`](04-state-management.md).

#### ADR-F3: Optimistic about *having answered*, never about the score
Tapping an option locks the choices immediately. The points are never predicted.
**Why.** Locking is a UI fact the client can know. The score is a server fact. Predicting it
risks showing a number the server then contradicts, and correcting a score downward in front of
someone is worse than a 100 ms wait.

#### ADR-F4: Identity lives in `sessionStorage`, scoped to the tab
The participant token, host token and admin token all use `sessionStorage`.
**Why.** It survives a reload (the case that matters) but not a tab close, and it scopes
identity to the tab — so two tabs in one browser are two different players, which is what makes
local multi-player testing possible at all. `localStorage` would make them the same player.
**Cost.** Closing the tab loses the session. Correct for a bearer credential that can drive a
live quiz.

#### ADR-F5: Wire types are hand-maintained, not generated
`entities/session/types.ts` and `entities/admin/types.ts` are written by hand to mirror
[root `04`](../../docs/04-api-contract.md).
**Why.** The contract document is the source of truth for *both* sides. Generating from OpenAPI
invites the habit of changing the server and regenerating without anyone reading what changed —
which is exactly how a contract silently breaks. Hand-maintaining makes the diff a decision.
**Cost.** A type can drift. Mitigated by `tsc --noEmit` in CI and by the types being small.

#### ADR-F6: The URL carries the session
`/join/:code`, `/play/:code`, `/host/:code`.
**Why.** It makes a session linkable (paste `/join/ABC123` into a chat) and makes a reload land
back in the same session. Opening `/play/:code` without having joined redirects to
`/join/:code`, so the code is never lost.

#### ADR-F7: One layout, responsive — no separate mobile app shell
A single layout that reflows: the leaderboard is a sidebar at `lg` and stacks below the question
on a phone.
**Why.** Players are on phones and hosts are on a laptop or a projector, but they are looking at
*the same session*. Two shells would double the surface for one product.

#### ADR-F8: Motion is meaning, not decoration
The leaderboard's layout animation is the only animation that carries information — a row
*sliding* from 4th to 2nd says "you just passed someone" in a way a re-rendered number cannot.
**Why.** It is the product's core claim made visible.
**Rule.** Everything honours `prefers-reduced-motion`, and no animation may be the *only* way
information is conveyed. See [`09`](09-motion-and-accessibility.md).

---

## 3. Rules that are not negotiable

1. **Never `fetch` in a component.** Go through `shared/api/client.ts` or `adminClient.ts`, so
   the error envelope is parsed in one place.
2. **Never compute a score, rank or correctness.** Render what arrived.
3. **Unknown socket frames are ignored, not errors** — that is what lets the server ship new
   frames without breaking a deployed client ([root `04`](../../docs/04-api-contract.md) §4).
4. **Leaderboard frames are applied only if `version` is newer.** Frames can arrive out of order
   across a reconnect, and rendering an older snapshot makes ranks visibly jump backwards.
5. **State updaters must be pure.** No ref mutation inside `setState` — React StrictMode
   double-invokes updaters, and an impure one silently drops updates. This cost us a real bug
   ([root `11`](../../docs/11-host-and-player-roles.md) §5.4).
6. **Storage access is always wrapped in try/catch.** Private mode and disabled storage throw;
   a storage failure must degrade the session, never break it.
