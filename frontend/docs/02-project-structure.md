# FE 02 — Project structure

```
frontend/
├── docs/                          this spec tier
├── index.html                     the shell — one <div id="root">
├── vite.config.ts                 aliases, and the /api proxy to :8080
├── firebase.json                  Hosting rewrite: /api/** → Cloud Run
└── src/
    ├── main.tsx                   bootstrap: QueryClient, Router, routes
    ├── index.css                  Tailwind v4 + @theme tokens
    │
    ├── pages/                     one component per route
    │   ├── JoinPage.tsx           /  and  /join/:code
    │   ├── PlayPage.tsx           /play/:code
    │   ├── HostPickerPage.tsx     /host
    │   ├── HostPage.tsx           /host/:code
    │   └── AdminPage.tsx          /admin  (shell + login + dashboard)
    │
    ├── features/
    │   ├── play/
    │   │   └── useQuizSession.ts  socket lifecycle, token storage, countdown
    │   ├── host/
    │   │   └── useHostSession.ts  the host's read-only live view
    │   ├── leaderboard/
    │   │   └── Leaderboard.tsx    the animated board (used by all three surfaces)
    │   └── admin/
    │       ├── QuizManager.tsx    list, inspect with answer key, delete
    │       ├── GenerateQuiz.tsx   AI generation + validator warnings
    │       └── SessionManager.tsx session control + simulated players
    │
    ├── entities/                  wire types ONLY — no behaviour
    │   ├── session/types.ts       mirrors docs/04 §1
    │   ├── session/frames.ts      mirrors docs/04 §3–§4
    │   └── admin/types.ts         mirrors backend/app/schemas/admin.py
    │
    ├── shared/
    │   ├── api/client.ts          REST + the ApiError envelope
    │   ├── api/adminClient.ts     admin REST + token storage
    │   ├── api/socket.ts          QuizSocket: reconnect with jittered backoff
    │   └── ui/primitives.tsx      Card, Button, TextInput, Banner, Spinner, ConnectionPill
    │
    └── store/
        └── quizStore.ts           Zustand: the player's socket-fed live state
```

---

## 1. Where does a new file go?

| It is… | Put it in | Test |
|---|---|---|
| A route | `pages/` | Is it reachable by URL? |
| A capability with state or effects | `features/<name>/` | Would another feature import it? If yes, it is `shared/` |
| A type that crosses the wire | `entities/<domain>/types.ts` | Does it appear in `docs/04`? |
| A widget with no domain knowledge | `shared/ui/` | Could it ship in any app? |
| Anything that talks to the server | `shared/api/` | Never in a component |
| Socket-pushed state | `store/` | Did it arrive unbidden? |

---

## 2. Naming

- Components `PascalCase.tsx`; hooks `useThing.ts`; everything else `camelCase.ts`.
- One component per file where it is exported; small private helpers stay in the same file,
  below the component that uses them (`LobbyCard`, `QuestionCard`, `FeedbackBar` in
  `PlayPage.tsx`).
- Imports use the `@/` alias, never `../../..`.

---

## 3. Why there are two API clients

`client.ts` is the player and host surface; `adminClient.ts` is the admin surface. They are
separate because the admin client does something the other must never do: it attaches an admin
bearer token to every request and **clears that token on a 401**, so an expired admin session
falls back to the login screen instead of every subsequent call failing identically.

Folding them together would mean one module that sometimes attaches an admin credential —
exactly the kind of "sometimes" that leaks a token onto a request that did not need it.

---

## 4. What is deliberately absent

| Not here | Why |
|---|---|
| A component library | Five primitives and one bespoke leaderboard. A dependency would be larger than the code it replaced |
| A form library | Two forms, three fields between them |
| An i18n layer | Single-locale product. Adding one later is mechanical; adding it now is speculative |
| A service worker / PWA manifest | A quiz is an online activity by definition — offline support would be a feature with nothing to do |
| Route-level code splitting | The whole bundle is 147 kB gzipped. Splitting it would add a loading state to save nothing |
