# FE 00 — Overview

The QuizRush web client: a React 19 SPA where learners play a live quiz, hosts run one, and
admins author the content.

This is the **frontend spec tier**. The root [`docs/`](../../docs/00-overview.md) covers the
system; these documents cover the client, and they are normative the same way — the specs are
written first and `frontend/src/` implements them.

---

## 1. What the client is responsible for

**It renders server state and collects input. It decides nothing.**

That single sentence is the client's whole design contract, and it is not a simplification —
scores, correctness, ranks, lateness and lifecycle are all decided server-side. A client that
recomputed any of them would eventually disagree with the server, and in a competitive product
a disagreement about the score is fatal to trust.

| The client owns | The server owns |
|---|---|
| Presentation, motion, layout | Scoring, ranking, correctness |
| Input capture and validation *hints* | Input validation *decisions* |
| Connection lifecycle and reconnect | Session lifecycle |
| Which screen you are on | Which question is open |
| A cosmetic countdown | The actual deadline |

The countdown is the clearest case: it is anchored to the server's `deadline_at`, corrected for
clock skew, and rendered purely to create urgency. Lateness is decided by the server from its
own stamp ([root ADR-002](../../docs/01-architecture.md#adr-002-the-server-owns-the-clock)).

---

## 2. The three surfaces

| Surface | Routes | Who | Doc |
|---|---|---|---|
| **Player** | `/`, `/join/:code`, `/play/:code` | Learners | [`06`](06-feature-play.md) |
| **Host** | `/host`, `/host/:code` | Whoever runs the session | [`07`](07-feature-host.md) |
| **Admin** | `/admin` | Content + operations | [`08`](08-feature-admin.md) |

They are deliberately separate, and a host is not a player
([root `11`](../../docs/11-host-and-player-roles.md) §2). The separation is enforced by the
server — a host connection has no participant and no way to answer — so the UI reflects a real
boundary rather than creating one.

---

## 3. Stack

React 19 · Vite 6 · TypeScript (strict) · Tailwind v4 · React Router 7 · TanStack Query 5 ·
Zustand 5 · Motion.

No component library. The surface is small (a card, a button, an input, a banner, a pill) and
the leaderboard — the one piece that matters — is bespoke either way. Justified per-choice in
[root `01`](../../docs/01-architecture.md) §5.

---

## 4. The docs

| Doc | What it answers |
|---|---|
| [`00-overview.md`](00-overview.md) | What the client is, and what it is not |
| [`01-architecture-and-decisions.md`](01-architecture-and-decisions.md) | Layering + **ADR-F1…F8** |
| [`02-project-structure.md`](02-project-structure.md) | Feature-Sliced Design, where a file goes |
| [`03-design-system.md`](03-design-system.md) | Tokens, primitives, the visual language |
| [`04-state-management.md`](04-state-management.md) | Query vs Zustand vs local — the state homes |
| [`05-api-and-realtime-client.md`](05-api-and-realtime-client.md) | REST client, wire types, the socket, reconnect |
| [`06-feature-play.md`](06-feature-play.md) | The player screen, join → play → results |
| [`07-feature-host.md`](07-feature-host.md) | The presenter screen |
| [`08-feature-admin.md`](08-feature-admin.md) | Quizzes, AI generation, sessions, test players |
| [`09-motion-and-accessibility.md`](09-motion-and-accessibility.md) | Animation budget, reduced motion, WCAG |
| [`10-wireframes-and-ux-flows.md`](10-wireframes-and-ux-flows.md) | Low-fi screens and the flows between them |
| [`11-testing-and-build.md`](11-testing-and-build.md) | What is verified, how, and what is not |

---

## 5. Running it

```bash
cd frontend
pnpm install
pnpm dev          # :5173, expects the API on :8080
pnpm typecheck    # the CI gate
pnpm build
```

`vite.config.ts` proxies `/api` to the backend, so the browser sees one origin in development —
which is also how it behaves in production behind the Firebase Hosting rewrite. The WebSocket
upgrade therefore takes the same path in both, and there is no environment where it is untested
([root `07`](../../docs/07-deployment.md) §3).
