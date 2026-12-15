# FE 08 — The admin console

`/admin` — `pages/AdminPage.tsx`, `features/admin/*`.

Backend contract: [root `10`](../../docs/10-admin-and-generation.md).

---

## 1. Shell

```
capabilities → disabled?  → explain, stop
             → enabled?   → token? → Dashboard
                          → none?  → Login
```

`GET /admin/capabilities` is public and unauthenticated, because the login screen needs to know
whether admin exists at all before it can offer to log in. It reports `admin_enabled` and
`generation_enabled`, and the UI reads it rather than guessing — showing a Generate button that
always 503s is worse than not showing it.

When admin is off the screen says why (`ADMIN_PASSWORD` is unset) instead of showing a login
form that cannot succeed.

---

## 2. Panels

### 2.1 `SessionManager` — live sessions

Join code, status pill, player count (bots marked 🤖), and the controls: **Host view**, **Start**
/ **Next** / **Finish**, **End**. Expanding a session reveals the test-player controls and a live
leaderboard.

Polls every 1.5 s rather than holding a socket ([`04`](04-state-management.md) §3).

### 2.2 Test players

Three sliders — count, accuracy, think time — then **Add players**. They join immediately and
answer as questions open, through the real scoring path.

This is what makes a live leaderboard demonstrable by one person. The copy says so: *"They join
now and answer as each question opens — through the same scoring path a human uses."* **Stop**
halts them and keeps their scores, because deleting rows mid-session would rewrite a board people
are looking at.

### 2.3 `QuizManager` — content

List, expand to inspect questions **with the answer key**, delete a question or a quiz, **Launch**
to create a session. Launch is disabled at zero questions — the server would reject it, and a
disabled button explains better than an error.

This is the only screen in the app that renders `correct_index`.

### 2.4 `GenerateQuiz` — AI authoring

Topic, count, difficulty, options per question, and an optional steer. On success it reports the
title and question count.

**It also reports the shortfall.** If fewer questions survived validation than were requested, a
red banner says so and lists every validator warning:

```
dropped — correct_answer is not one of the choices
repaired — duplicate options removed
```

A generation that silently drops half its output looks identical to one that worked. Surfacing
the difference is the whole point of returning `requested_count` alongside `question_count`
([root `10`](../../docs/10-admin-and-generation.md) §3.3).

---

## 3. The host token is offered, not pushed

Creating a session returns a host token shown exactly once — only its hash is stored. An admin
does not need it (they can drive any session), so it sits behind a `<details>` labelled *"Host
token (for a non-admin host — shown once)"*, next to a prominent **Open host view**.

Presenting it as the primary artefact would imply you must keep it. You do not.

---

## 4. Acceptance criteria

| # | Criterion | Verified by |
|---|---|---|
| AC-1 | Admin off → explained, not a dead login form | `test_admin.py::test_admin_disabled_by_default` |
| AC-2 | Wrong password → clear error, no token stored | `::test_login_rejects_the_wrong_password` |
| AC-3 | An expired token drops to login, not repeated failures | 401 handling in `adminClient.ts` |
| AC-4 | Generation off → the panel explains instead of offering a failing button | `::test_generation_unavailable_without_a_key` |
| AC-5 | A generation shortfall is shown in red with warnings | `GenerateQuiz`; server side in `test_generation.py` |
| AC-6 | Answer keys appear here and nowhere else | `::test_add_questions_and_read_the_answer_key` |
| AC-7 | Sessions can be driven without a host token | `::test_admin_drives_a_session_without_the_host_token` |
| AC-8 | Test players can be added and stopped, keeping scores | `::test_bots_join_as_real_participants`, `::test_clearing_bots_keeps_their_scores` |
| AC-9 | A quiz with no questions cannot be launched | Button disabled; server returns `invalid_state` |
