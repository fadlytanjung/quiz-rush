# frontend/CLAUDE.md — QuizRush web client

React 19 + Vite + TypeScript SPA for a live quiz: players play, hosts run, admins author.
Implement from [`frontend/docs/`](docs/00-overview.md). Read the root
[`/CLAUDE.md`](../CLAUDE.md) first.

## Stack
React 19 · Vite 6 · TS (strict) · Tailwind v4 · React Router 7 · TanStack Query 5 · Zustand 5 ·
Motion. No component library, no form library, no i18n layer — see
[`02`](docs/02-project-structure.md) §4 for why each is absent. Tests: `tsc --noEmit` +
`vite build` are the gate; the gap is stated in [`11`](docs/11-testing-and-build.md) §4.

## Architecture (ADR-F1…F8 in [`01`](docs/01-architecture-and-decisions.md))
**Feature-sliced:** `pages → features → entities/shared/store`. No cross-feature imports.
**State homes, never mixed:** TanStack Query (you asked over HTTP) · Zustand (it arrived over
the socket) · `useState` (only this component cares) · `sessionStorage` (tokens).

## Key docs
| Topic | Doc |
|---|---|
| Layering + ADRs | [`01`](docs/01-architecture-and-decisions.md) |
| Where a file goes | [`02`](docs/02-project-structure.md) |
| Tokens, primitives, copy | [`03`](docs/03-design-system.md) |
| State homes, the staleness guard | [`04`](docs/04-state-management.md) |
| REST client, wire types, socket, reconnect | [`05`](docs/05-api-and-realtime-client.md) |
| Player · Host · Admin screens | [`06`](docs/06-feature-play.md) · [`07`](docs/07-feature-host.md) · [`08`](docs/08-feature-admin.md) |
| Motion budget, reduced motion, WCAG | [`09`](docs/09-motion-and-accessibility.md) |
| Wireframes and flows | [`10`](docs/10-wireframes-and-ux-flows.md) |
| Testing and build | [`11`](docs/11-testing-and-build.md) |

## Non-negotiable rules
- **The client decides nothing** (ADR-F1). Scores, ranks, correctness, lateness and lifecycle
  come from the server and are rendered as received. Never recompute one.
- **Never `fetch` in a component.** Go through `shared/api/client.ts` or `adminClient.ts` so the
  error envelope is parsed in one place. Branch on `error.code`, never on `message`.
- **Wire types are hand-maintained** in `entities/*/types.ts`, mirroring
  [`docs/04-api-contract.md`](../docs/04-api-contract.md), `snake_case` end to end. Grep the
  contract before changing one (ADR-F5).
- **`QuestionPublic` has no `correct_index`, and must never gain one.** The host uses a separate
  `QuestionAdminView`. Two types, not one optional field.
- **Unknown socket frames are ignored, not errors** — that is what lets the server ship new
  frames without breaking a deployed client.
- **Leaderboard frames apply only if `version` is newer.** Out-of-order arrival across a
  reconnect would otherwise make ranks jump backwards.
- **State updaters must be pure.** No ref mutation inside `setState` — StrictMode double-invokes
  updaters and an impure one silently drops updates. This was a real bug
  ([root `11`](../docs/11-host-and-player-roles.md) §5.4).
- **Optimistic about having answered, never about the score** (ADR-F3).
- **Wrap every storage access in try/catch.** Private mode throws; storage failure degrades the
  session, never breaks it.
- **Motion honours `prefers-reduced-motion`**, and no animation is the only way information is
  conveyed. `tabular-nums` on every changing number.
- **The countdown is cosmetic.** The server decides lateness.

## Run it (local)
```bash
cd frontend
pnpm install && pnpm dev        # :5173, expects the API on :8080
pnpm typecheck && pnpm build    # the CI gate
```
`vite.config.ts` proxies `/api` to :8080, so the browser sees one origin — the same shape as the
production Hosting rewrite, which is why the WebSocket path is never untested.
