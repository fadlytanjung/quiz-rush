# FE 05 — API client, wire types, and the socket

Both halves mirror [root `04`](../../docs/04-api-contract.md). That document is the source of
truth for **both sides of the wire**; nothing here invents a field.

---

## 1. Wire types

`entities/session/types.ts`, `entities/session/frames.ts`, `entities/admin/types.ts` — hand
maintained (ADR-F5), types only, no behaviour.

They are `snake_case` end to end. Converting to camelCase at the boundary would mean every
debugging session translating between what the network tab shows and what the code says — a
permanent tax to satisfy a naming convention.

### 1.1 What a type omits is part of the contract

```ts
export interface QuestionPublic {
  id: string; index: number; prompt: string;
  choices: string[]; time_limit_seconds: number;
  // no correct_index — the server does not send it while a question is open
}

export interface QuestionAdminView {
  /* …the same, plus… */ correct_index: number; explanation: string | null;
}
```

Two types rather than one optional field. An optional `correct_index?: number` would compile
happily against a frame that leaked it, and would let a component render it "if present" —
turning a protocol guarantee into a runtime accident. Separate types make the player frame
structurally incapable of carrying the key
([root `11`](../../docs/11-host-and-player-roles.md) §3).

---

## 2. REST — `shared/api/client.ts`

Every error shares one envelope, so one parser covers all of them:

```ts
export class ApiError extends Error {
  readonly code: string;      // branch on this — stable
  readonly status: number;
  readonly requestId: string; // the handle a user can quote in a report
}
```

**Branch on `code`, never on `message`.** Messages are user-facing copy and will be reworded;
codes are contract. `JoinPage` maps codes to friendly copy:

```ts
const MESSAGES = {
  session_not_found: "No quiz found with that code. Double-check it with your host.",
  session_ended:     "That quiz has already finished.",
  name_taken:        "Someone in this quiz is already using that name. Try another.",
  session_full:      "This quiz is full.",
};
```

A non-JSON body means we never reached the app — a proxy or gateway answered — so it becomes
`service_unavailable` rather than a parse crash.

The admin client additionally **clears the stored token on a 401**, so an expired admin session
falls back to the login screen instead of every later call failing identically.

---

## 3. The socket — `shared/api/socket.ts`

One class, two roles. The first frame decides which:

```ts
new QuizSocket({ type: "join", participant_token }, handlers);                    // player
new QuizSocket({ type: "join_host", join_code, host_token }, handlers, "host_joined"); // host
```

Same endpoint, same reconnect logic, same backpressure behaviour. A host is just a connection
that cannot answer ([root `11`](../../docs/11-host-and-player-roles.md) §2).

### 3.1 Credentials ride in the first frame

Never in the URL. Query strings land in access logs and proxy logs, and a token in a log is a
leaked token. The browser cannot set headers on a WebSocket handshake, so the first frame is the
only correct place.

### 3.2 Reconnect

```
0.5s → 1s → 2s → 4s → 8s → 10s (capped), each × random(0.7, 1.3)
```

Jittered so an instance dying does not bring every client back as one synchronised herd.

**The backoff resets on the acknowledgement frame, not on `open`.** A server that accepts the
socket and then rejects the credential would otherwise produce a tight reconnect loop:

```ts
if (frame.type === this.ackType) {   // "joined" | "host_joined"
  this.attempt = 0;
  this.handlers.onStateChange("open");
}
```

`ackType` is a constructor parameter because a host's acknowledgement is `host_joined`.

### 3.3 Reconnect is resume — there is nothing else to do

The client holds no replay buffer and no reconciliation logic, because the `joined` frame is a
complete snapshot. Reconnecting means: open a socket, send the token, adopt the state that comes
back. First-connect and resume are the same code path, so resume is exercised every time anyone
connects.

An undecodable frame is dropped rather than tearing down a healthy socket, and `onerror` does
nothing — `onclose` always follows, and handling both would schedule two reconnects for one
failure.

---

## 4. Frame handling

```ts
switch (frame.type) {
  case "joined": /* … */
  default: break;   // unknown frames are IGNORED, not errors
}
```

The default case is a contract requirement, not laziness: it is what lets the server ship new
frame types without breaking a client that is already deployed
([root `04`](../../docs/04-api-contract.md) §4).

---

## 5. Clock skew

`question_started` carries `server_time`. The client computes the offset once per frame and
renders `deadline_at - offset`, so a machine with a wrong system clock still shows a sane
countdown.

It is cosmetic regardless: the server decides lateness from its own stamp
([root ADR-002](../../docs/01-architecture.md#adr-002-the-server-owns-the-clock)). The countdown
exists to create urgency, not to decide anything.
