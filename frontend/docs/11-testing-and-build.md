# FE 11 — Testing and build

---

## 1. What is verified today

| Gate | Command | Catches |
|---|---|---|
| **Types** | `pnpm typecheck` | Contract drift, wrong frame shapes, unused code (`noUnusedLocals`) |
| **Build** | `pnpm build` | Anything that breaks bundling |
| **Server behaviour** | `cd backend && make test` | Every rule the client renders |
| **Browser flows** | Chrome DevTools Protocol scripts | That the screens actually work |

`tsconfig` runs `strict` plus `noUncheckedIndexedAccess`, `noUnusedLocals` and
`noUnusedParameters`. Strict index access matters more than it sounds: `choices[i]` is
`string | undefined`, so a leaderboard or option list cannot silently render `undefined`.

---

## 2. Why there are no component unit tests

**The client holds no business logic worth unit-testing.** Scores, ranks, correctness and
lifecycle are all server-side (ADR-F1), and the store is a switch that copies server values into
state. A test asserting "given this frame, the store holds these values" would restate the
switch.

What *can* break is the wiring — does a frame reach the screen, does a reload restore state, does
a new player appear — and that is covered where it is real:

- **Server-side**, by the 175 tests that drive actual WebSocket clients
- **Browser-side**, by CDP scripts that drive the real UI

The one genuinely client-side bug found so far proves the point: the host leaderboard never
updated because a `setState` updater mutated a ref, and StrictMode double-invocation discarded
every update ([root `11`](../../docs/11-host-and-player-roles.md) §5.4). A shallow render test
would not have caught it; driving the real browser did.

**This is a trade-off, not a claim that tests are unnecessary.** The honest gap is §4.

---

## 3. Browser verification

CDP-driven scripts open real tabs, drive the real UI and assert on rendered text. They verified,
among others:

| Check | Result |
|---|---|
| A second player appears on the first player's board with no other action | ✅ |
| The host cannot answer and sees the answer key | ✅ |
| URLs carry the session code | ✅ |
| Answer, feedback and score survive a page reload | ✅ |
| The lobby lists players in arrival order | ✅ |

These are currently run on demand rather than in CI. Promoting them to Playwright is the single
highest-value testing improvement available.

---

## 4. Honest gaps

| Missing | Why it matters | Cost to add |
|---|---|---|
| **Playwright in CI** | The browser checks are manual, so a regression is caught only when someone looks | Low — the CDP scripts are most of the work |
| **A11y automation** (`axe`) | Semantics are correct by construction but unverified | Low |
| **Screen-reader pass** | Untested with VoiceOver/NVDA | Manual |
| **Visual regression** | The leaderboard animation is the product; a CSS change could break it invisibly | Medium |
| **Bundle-size budget** | 147 kB gzipped today, nothing stops it growing | Low |
| **Cross-browser** | Chromium only | Medium |

Listing these is the point. Claiming the frontend is "tested" because `tsc` passes would be
overclaiming — types prove shape, not behaviour.

---

## 5. Build

```bash
pnpm dev        # :5173, proxies /api → :8080
pnpm typecheck  # tsc --noEmit
pnpm build      # tsc -b && vite build → dist/
pnpm preview    # serve dist/ locally
```

Output: ~465 kB raw, **~147 kB gzipped**, one chunk. Not split: route-level splitting would add
a loading state to save nothing at this size, and the player screen is the one place a spinner
is least welcome.

### 5.1 Environment

| Variable | Default | When to set |
|---|---|---|
| `VITE_API_BASE_URL` | `/api/v1` | Only if the API is on another origin |
| `VITE_WS_BASE_URL` | derived from `location` | Same |

Both are unset in dev *and* in production: the Vite proxy and the Firebase Hosting rewrite both
keep the API same-origin. That is deliberate — it means the WebSocket upgrade takes the same
path in development as in production, so there is no environment where the socket is untested
([root `07`](../../docs/07-deployment.md) §3).

Only `VITE_*` public config ever reaches the client. No secrets.
