# FE 09 — Motion and accessibility

---

## 1. Motion is meaning (ADR-F8)

There is one animation in this app that carries information, and it is the reason the library is
here at all: **a leaderboard row sliding from 4th to 2nd**. That movement says "you just passed
someone" in a way a re-rendered number cannot. It is the product's core claim — *the leaderboard
updates live* — made visible.

Everything else is restraint.

| Animation | Where | Carries meaning? |
|---|---|---|
| Row reordering (`layout`) | Leaderboard | **Yes** — you overtook someone |
| Score flash mint → white | Leaderboard | **Yes** — this number just changed |
| Row enter/exit | Leaderboard | Yes — someone joined or left |
| Feedback slide-in | After answering | Mild — draws the eye to the result |
| Countdown bar | Question | Yes — time remaining |
| Lobby hourglass pulse | Lobby | No. Decorative, and the only one |

Springs (`stiffness: 420, damping: 34`) rather than eased tweens: a rank change should feel
physical, and a spring settles naturally when several rows move at once.

---

## 2. Performance rules

- **Animate `transform` and `opacity` only.** Both are compositor properties, so they do not
  trigger layout or paint. Motion's `layout` prop uses transforms under the hood.
- **`tabular-nums` on every changing number.** Without it digits have different widths and the
  leaderboard column jitters on each update — the most visible flaw on a screen that updates
  several times a second.
- **Key the score element by value** (`key={entry.score}`) so React remounts it and the flash
  replays. Cheap: one span.
- **The countdown ticks at 100 ms**, not per frame. Smooth enough for a progress bar, and it
  animates via Motion rather than re-rendering the tree.

The fan-out budget is the server's problem, and it is solved there by coalescing broadcasts to
one per 150 ms ([root `05`](../../docs/05-realtime-and-scale.md) §4.2). The client can assume a
bounded update rate — which is what makes layout animation affordable at all.

---

## 3. Reduced motion

Global, in `index.css`:

```css
@media (prefers-reduced-motion: reduce) {
  *, *::before, *::after {
    animation-duration: 0.001ms !important;
    animation-iteration-count: 1 !important;
    transition-duration: 0.001ms !important;
  }
}
```

Every animation here is decorative *in the sense that matters*: the information is always also
present as text or position. A user who suppresses motion still sees the rank number change, the
score change, and the feedback banner — they simply do not see them move.

A flashing, constantly-reordering leaderboard is a genuine vestibular problem, not a preference.

---

## 4. Accessibility

### 4.1 Colour is never the only signal

| Signal | Colour | Also |
|---|---|---|
| Correct answer | mint | ✓ glyph, "Correct!" in words |
| Wrong answer | coral | "Not quite.", the correct option marked |
| Connection state | mint/gold/coral | The word: Live / Connecting / Offline |
| Your row | brand tint | The word "you" |
| Rank 1–3 | medal emoji | The rank number remains |

Required for colour-blind users, and it also survives a projector with poor colour reproduction —
which is exactly where the host screen ends up.

### 4.2 Structure and semantics

- The leaderboard is an `<ol>` of `<li>`; ranks are real list semantics, not styled divs.
- Answer options are `<button>`s — keyboard-operable and focusable for free.
- Inputs have real `<label htmlFor>`; join code and name are properly associated.
- `ConnectionPill` is `role="status" aria-live="polite"` — a connection change is announced
  without stealing focus.
- Error banners are `role="alert"`.

### 4.3 Focus

A global `:focus-visible` outline (2px brand, 2px offset, rounded) is never removed. A quiz is
played fast, often on a keyboard, and the most common a11y regression is a designer removing the
focus ring; putting it in base styles makes that a deliberate act.

### 4.4 Targets and contrast

Options are `py-4` (≈56 px tall) — comfortably above the 44 px touch target guidance, on the one
screen where speed makes mis-taps likely. Body text is `slate-100`/`slate-300` on `ink-900`,
which clears WCAG AA; `slate-500` is used only for non-essential secondary text.

---

## 5. Not done

- **No automated a11y gate.** `axe` in CI is the obvious next step; this is currently manual.
- **No screen-reader pass.** Semantics are correct by construction but untested with VoiceOver
  or NVDA. Stated rather than implied — see [`11`](11-testing-and-build.md) §4.
- **Live-region announcements for score changes** are deliberately absent: a leaderboard that
  announces every update would be unusable. The right design is a summary at question close, and
  that is unbuilt.
