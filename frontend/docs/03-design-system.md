# FE 03 — Design system

---

## 1. The visual idea

A dark, calm surface with one loud element: **the number that is changing**. A quiz screen has
exactly one thing worth looking at at any moment — the question, then your result, then your
rank — and the design exists to make that unambiguous.

Dark by default because the host screen is often projected and the player screen is often a
phone in a bright room; a dark field makes the coloured feedback states (green correct, coral
wrong) unmistakable at a glance.

---

## 2. Tokens

Tailwind v4 keeps the theme in CSS (`src/index.css`), so the tokens are one readable block and
are available to plain CSS as custom properties.

```css
@theme {
  --color-ink-950: #070b18;   /* page ground */
  --color-ink-900: #0b1020;   /* card base */
  --color-ink-800: #141a30;   /* card top */

  --color-brand-500: #5b7cfa; /* primary action, "you" */
  --color-mint-400:  #35e0a1; /* correct, live */
  --color-coral-500: #f2556b; /* wrong, destructive, urgent */
  --color-gold-400:  #ffce4f; /* connecting, lobby */

  --font-display: "Outfit", ui-sans-serif, system-ui, sans-serif;
}
```

**Semantic, not decorative.** Mint always means correct-or-healthy; coral always means
wrong-or-destructive; gold always means waiting. A colour never means two things — so a player
learns the palette in one question and never has to re-read it.

The page ground is a two-stop radial gradient over `ink-950`. It is the only gradient in the
app: it gives depth without competing with content.

---

## 3. Primitives

`shared/ui/primitives.tsx` — five components, no library.

| Component | Purpose | Notes |
|---|---|---|
| `Card` | Every content surface | `.glass`: a subtle vertical gradient, hairline border, deep soft shadow |
| `Button` | `primary` / `ghost` / `danger`, `md` / `lg` | `active:translate-y-px` for physicality; disabled at 45% |
| `TextInput` | All text entry | Brand-coloured focus border |
| `Banner` | `info` / `error` / `success` | `role="alert"` when error |
| `ConnectionPill` | Socket state, always visible in a session | `role="status" aria-live="polite"`; pulses when not `open` |
| `Spinner` | In-button busy state | |

**`ConnectionPill` is not decoration.** A silent socket is the worst failure this product has —
the screen looks fine and is simply frozen. A persistent, honest indicator is what turns that
from "the app is broken" into "my connection dropped, it is coming back".

---

## 4. Type

`Outfit` for display (headings, scores, join codes); the system stack for body.

**Every number that changes uses `tabular-nums`.** Without it, digits have different widths and
the whole leaderboard column jitters on every update — which, on a board that updates several
times a second, is the single most noticeable rendering flaw. This is a hard rule, not a
preference.

Join codes are set at `text-6xl` with `tracking-[0.25em]` on the host screen. They exist to be
read aloud across a room and typed on a phone, so they are treated as a display element, not as
text.

---

## 5. Layout

One responsive layout, no separate shells (ADR-F7):

- **Session screens** — `max-w-6xl`. At `lg`, question and leaderboard sit side by side
  (`lg:grid-cols-[1fr_360px]`); below that they stack, question first.
- **Entry screens** (join, login) — `max-w-sm/lg`, vertically centred.
- **Admin** — `max-w-6xl`, two columns at `lg`.

Answer options are a 2×2 grid at `sm` and up, stacked below — thumb-reachable on a phone,
scannable on a projector.

### 5.1 The one-thing rule

Each state has a single dominant element:

| State | The loud thing |
|---|---|
| Lobby (player) | "You're in!" + the live player count |
| Lobby (host) | **The join code**, at display size |
| Question open | The prompt, then the options |
| Answered | The result banner and the points |
| Question closed | The correct answer, highlighted |
| Ended | The final standings |

When the session ends the layout **collapses to one column** — the final card already carries
the standings, so a second copy beside it is noise.

---

## 6. Feedback states

| State | Border | Fill | Meaning |
|---|---|---|---|
| Correct | `mint-400/60` | `mint-500/18` | Right — the revealed answer |
| Chosen wrong | `coral-400/60` | `coral-500/18` | You picked this and it was wrong |
| Chosen, unrevealed | `brand-400/60` | `brand-500/18` | Locked in, waiting |
| Not chosen, after reveal | `white/10`, 50% opacity | — | Dimmed, out of the way |

Colour is never the only signal: the correct option also carries a ✓, the result banner states
"Correct!" or "Not quite." in words, and the points are shown numerically. Required for
colour-blind users, and it also survives a projector with bad colour ([`09`](09-motion-and-accessibility.md) §4).

---

## 7. Copy

Plain, short, second person. It states what happened and what to do next.

| Situation | Say | Not |
|---|---|---|
| Reconnecting | "Connection dropped — reconnecting. Your score is safe." | "Error: WebSocket closed" |
| Duplicate answer | "You'd already answered — showing your original result." | *(silence)* |
| Session over | "This session has finished. Create a new session to run the quiz again." | "invalid_state" |
| Hosting | "You're the host — you won't be playing." | *(nothing)* |

Two of these exist because of real confusion during testing: the duplicate-answer line explains
why a frantic double-tap did not double the score, and the hosting line answers "why can't I
answer?" before it is asked.
