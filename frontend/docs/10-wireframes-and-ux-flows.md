# FE 10 — Wireframes and UX flows

Low-fidelity, deliberately. These fix *what is on screen and why*; the visual language is
[`03`](03-design-system.md).

---

## 1. The whole product, in one flow

```mermaid
flowchart TD
    A["/admin<br/>author + launch"] -->|"creates a session"| C{{"join code"}}
    C --> H["/host/:code<br/>presenter"]
    C --> J["/join/:code<br/>players"]
    J --> P["/play/:code"]
    H -->|"Start"| Q["question opens"]
    Q --> P
    P -->|"answer"| S["scored"]
    S --> LB["leaderboard re-ranks"]
    LB --> H
    LB --> P
    H -->|"Next / End"| Q
```

The admin creates content and a session; the host drives it; players play it. The join code is
the only thing that has to travel between people.

---

## 2. Player — join

```
┌──────────────────────────────┐
│             ⚡                │
│          QuizRush            │
│  Live vocabulary quizzes.    │
│  Answer fast — speed is      │
│  worth points.               │
│ ┌──────────────────────────┐ │
│ │ Quiz code                │ │
│ │ ┌──────────────────────┐ │ │
│ │ │    D E M O 0 1       │ │ │  ← centred, tracked, uppercased as you type
│ │ └──────────────────────┘ │ │
│ │ Your name                │ │
│ │ ┌──────────────────────┐ │ │
│ │ │ Alex                 │ │ │
│ │ └──────────────────────┘ │ │
│ │ ┌──────────────────────┐ │ │
│ │ │      Join quiz       │ │ │  ← disabled until both are filled
│ │ └──────────────────────┘ │ │
│ └──────────────────────────┘ │
│  Running the demo? Use       │
│  DEMO01, or host a quiz.     │
└──────────────────────────────┘
```

On `/join/:code` the code is prefilled and only the name is needed. The code field is styled as
a display element because it is read aloud and typed under time pressure.

---

## 3. Player — lobby, question, answered

```
LOBBY                                  QUESTION
┌───────────────┬──────────────┐       ┌───────────────┬──────────────┐
│ Quiz title    │ Leaderboard  │       │ Quiz · Q1/10  │ Leaderboard  │
│ Code DEMO01   │ 2 players    │       │        0  Live│ 2 players    │
│               │              │       │               │              │
│      ⏳       │ 1 sarah  you │       │ Pick your  16s│ 1 sarah  you │
│  You're in!   │ 2 raju       │       │ ▓▓▓▓▓▓▓░░░░░░ │ 2 raju       │
│ Waiting for   │              │       │               │              │
│ the host.     │              │       │ Which word    │              │
│ 2 players are │              │       │ means 'to     │              │
│ here.         │              │       │ postpone'?    │              │
│               │              │       │ ┌────┐ ┌────┐ │              │
│               │              │       │ │A   │ │B   │ │              │
│               │              │       │ └────┘ └────┘ │              │
│               │              │       │ ┌────┐ ┌────┐ │              │
│               │              │       │ │C   │ │D   │ │              │
└───────────────┴──────────────┘       └───────────────┴──────────────┘

ANSWERED
┌───────────────────────────────┬──────────────┐
│ Answer locked in          15s │ Leaderboard  │
│ Which word means 'to postpone'?│ 1 sarah 147 │  ← re-ranked live
│ ┌──────────┐ ┌──────────┐     │ 2 raju    0 │
│ │A deter   │ │B defy    │     │              │
│ └──────────┘ └──────────┘     │              │
│ ┌══════════┐ ┌──────────┐     │              │
│ ║C defer ✓ ║ │D define  │     │  ← chosen + correct: mint
│ └══════════┘ └──────────┘     │              │
├───────────────────────────────┤              │
│ Correct!               +147   │              │
│ Nice and quick.   147 total   │              │
└───────────────────────────────┴──────────────┘
```

At `<lg` the leaderboard stacks below the question. **On reload, the "answered" state above is
restored in full** from `joined.current_answer` — selection, correctness, points and score.

---

## 4. Host — lobby and question

```
LOBBY                                          QUESTION
┌──────────────────────┬────────────┐          ┌──────────────────────┬────────────┐
│ Quiz title  HOSTING  │ Leaderboard│          │ Quiz  HOSTING        │ Join code  │
│ Waiting to start  2  │ 2 players  │          │ Question 1 of 10   2 │  FQ59NP    │
│                      │            │          │                      ├────────────┤
│  Players join with   │ 1 sarah  0 │          │ Question 1/10    17s │ Leaderboard│
│  ┌────────────────┐  │ 2 raju   0 │          │ If you finish a      │ 1 sarah 147│
│  │   F Q 5 9 N P  │  │            │          │ project 'at the      │ 2 raju    0│
│  └────────────────┘  │            │          │ eleventh hour'…      │            │
│  localhost/play/…    │            │          │ ┌════════┐ ┌───────┐ │            │
│                      │            │          │ ║A Right ✓║ │B Exact│ │  ← key shown
│   ┌──────────────┐   │            │          │ └════════┘ └───────┘ │            │
│   │  Start quiz  │   │            │          │ ┌────────┐ ┌───────┐ │            │
│   └──────────────┘   │            │          │ │C After │ │D Very │ │            │
│  You're the host —   │            │          │ └────────┘ └───────┘ │            │
│  you won't be playing│            │          │ [Next question][End] │            │
└──────────────────────┴────────────┘          └──────────────────────┴────────────┘
```

The join code is the loud element in the lobby and shrinks to a side card once running. The host
sees the answer key throughout; players never receive it.

---

## 5. Admin

```
┌─────────────────────────────────────────────┬──────────────────────────┐
│ Admin console       [Player view][Sign out] │                          │
├─────────────────────────────────────────────┤ Generate with AI         │
│ Live sessions                            1  │        gemini-3.1-flash  │
│ ┌─────────────────────────────────────────┐ │ Topic                    │
│ │ DEMO01  ACTIVE     [Host view][Next][End]│ │ ┌──────────────────────┐ │
│ │ Everyday English · 11 players (6 🤖)     │ │ │ phrasal verbs …      │ │
│ │ ┌─────────────────┬────────────────────┐ │ │ └──────────────────────┘ │
│ │ │ Test players    │ Leaderboard        │ │ │ [10▾] [Inter▾] [4▾]      │
│ │ │ How many: 5 ▬▬▬ │ 1 Rizky      578   │ │ │ ┌──────────────────────┐ │
│ │ │ Accuracy: 70% ▬ │ 2 Vina       436   │ │ │ │    Generate quiz     │ │
│ │ │ Think: 3.0s ▬▬  │ 3 Budi       436   │ │ │ └──────────────────────┘ │
│ │ │ [Add players]   │ 4 Gilang     431   │ │ │ ✓ Created … 10 questions │
│ │ └─────────────────┴────────────────────┘ │ │ ⚠ 2 of 12 failed         │
│ └─────────────────────────────────────────┘ │   validation             │
├─────────────────────────────────────────────┤ dropped — correct_answer │
│ Quizzes                                  3  │   not among choices      │
│ ┌─────────────────────────────────────────┐ │                          │
│ │ Time and Deadline Idioms [Launch][Del]  │ │                          │
│ │ 10 questions · 100 pts + up to 50 speed │ │                          │
│ └─────────────────────────────────────────┘ │                          │
└─────────────────────────────────────────────┴──────────────────────────┘
```

Expanding a quiz reveals its questions **with the answer key** — the only place in the app that
renders one.

---

## 6. Error and edge states

| Situation | What the user sees |
|---|---|
| Unknown code | "No quiz found with that code. Double-check it with your host." |
| Ended session | "That quiz has already finished." |
| Name taken | "Someone in this quiz is already using that name. Try another." |
| Socket dropped | Pill → `Reconnecting`, banner: "Your score is safe." |
| Answered twice | "You'd already answered — showing your original result." |
| Host of a finished session | 🏁 "This session has finished." + **Host a new session** |
| Not the host | 🔑 "You aren't the host of ABC123" + sign-in / join-as-player |
| Admin disabled | "This deployment has no ADMIN_PASSWORD set." |
| Generation disabled | "AI generation is off on this deployment." |
| Quiz with no questions | **Launch** disabled |

Every one names the cause and offers the next action. None shows a raw error code — though every
REST error carries a `request_id` for support.
