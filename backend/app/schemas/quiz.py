"""Wire types for quizzes, sessions and questions. Mirrors docs/04 §1."""

from __future__ import annotations

import datetime as dt
import uuid

from pydantic import BaseModel, Field


class QuizSummary(BaseModel):
    id: uuid.UUID
    title: str
    description: str | None = None
    question_count: int


class QuestionPublic(BaseModel):
    """A question as a participant may see it.

    `correct_index` is absent *by construction* — the field does not exist on this model, so it
    cannot leak through a careless `.model_dump()`. It is revealed only in `answer_result` (to
    the participant who has now committed) and in `question_ended` (docs/04 §4.3).
    """

    id: uuid.UUID
    index: int
    prompt: str
    choices: list[str]
    time_limit_seconds: int


class SessionPublic(BaseModel):
    id: uuid.UUID
    quiz_id: uuid.UUID
    quiz_title: str
    join_code: str
    status: str
    question_count: int
    current_question_index: int
    participant_count: int = 0
    question_started_at: dt.datetime | None = None


class ParticipantPublic(BaseModel):
    id: uuid.UUID
    display_name: str
    score: int
    correct_count: int


class AnswerSnapshot(BaseModel):
    """A participant's stored answer to the question that is currently open.

    Returned in the `joined` frame so a page reload restores what the learner was looking at —
    their chosen option, whether it was right, and what it earned. Without it, a refresh left
    the choices locked with no feedback and no highlight, which reads as "my answer was lost"
    even though the row was in the database the whole time (docs/11 §4).
    """

    question_id: uuid.UUID
    choice_index: int
    correct: bool
    correct_index: int
    points_awarded: int
    is_late: bool


class QuestionAdminView(BaseModel):
    """The question as the HOST sees it — answer key included.

    A separate model from `QuestionPublic` rather than an optional field on it: the player frame
    physically cannot carry `correct_index`, so it cannot leak through a careless change.
    """

    id: uuid.UUID
    index: int
    prompt: str
    choices: list[str]
    time_limit_seconds: int
    correct_index: int
    explanation: str | None = None


class LeaderboardEntry(BaseModel):
    rank: int
    participant_id: uuid.UUID
    display_name: str
    score: int
    correct_count: int


class LeaderboardFrame(BaseModel):
    """A full snapshot, never a delta.

    Snapshot semantics are what make two things safe: dropping the oldest queued frame under
    backpressure (F7 AC-1), and at-most-once event delivery (docs/05 §6.2). Introducing a delta
    frame would quietly invalidate both.
    """

    version: int
    participant_count: int
    entries: list[LeaderboardEntry]
    # The recipient's own row, present only when they are outside the top N. Attached per
    # socket; the `entries` list above is rendered once per session per tick (docs/05 §4.3).
    own: LeaderboardEntry | None = None


# ── Requests ────────────────────────────────────────────────────────────────────────────────


class CreateSessionRequest(BaseModel):
    quiz_id: uuid.UUID
    max_participants: int | None = Field(default=None, ge=1, le=10_000)


class CreateSessionResponse(BaseModel):
    session: SessionPublic
    # Shown once. Not retrievable — only its hash is stored (docs/03 §2.3).
    host_token: str


class JoinRequest(BaseModel):
    join_code: str = Field(min_length=1, max_length=16)
    display_name: str = Field(min_length=1, max_length=24)


class JoinResponse(BaseModel):
    participant: ParticipantPublic
    participant_token: str
    session: SessionPublic
    question: QuestionPublic | None = None
    leaderboard: LeaderboardFrame


class QuestionStats(BaseModel):
    question_id: uuid.UUID
    prompt: str
    correct_index: int
    distribution: list[int]
    answered_count: int


class HealthResponse(BaseModel):
    status: str
    postgres: bool | None = None
    redis: bool | None = None
