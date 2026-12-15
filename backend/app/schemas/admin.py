"""Admin wire types (docs/10 §2)."""

from __future__ import annotations

import datetime as dt
import uuid

from pydantic import BaseModel, Field


class AdminLoginRequest(BaseModel):
    password: str


class AdminLoginResponse(BaseModel):
    admin_token: str
    expires_in_seconds: int


class AdminCapabilities(BaseModel):
    """What this deployment can actually do.

    The admin UI reads this instead of guessing: generation is unavailable without a Gemini key,
    and showing a button that always 503s is worse than not showing it.
    """

    admin_enabled: bool
    generation_enabled: bool
    simulation_max_bots: int
    model: str | None = None


class QuestionAdmin(BaseModel):
    """A question WITH its answer key. Admin-only — never served to a participant."""

    id: uuid.UUID
    position: int
    prompt: str
    choices: list[str]
    correct_index: int
    time_limit_seconds: int
    explanation: str | None = None


class QuizAdmin(BaseModel):
    id: uuid.UUID
    title: str
    description: str | None = None
    base_points: int
    speed_bonus_max: int
    question_count: int
    created_at: dt.datetime
    questions: list[QuestionAdmin] = Field(default_factory=list)


class CreateQuizRequest(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=1000)
    base_points: int = Field(default=100, ge=0, le=10_000)
    speed_bonus_max: int = Field(default=50, ge=0, le=10_000)


class QuestionInput(BaseModel):
    prompt: str = Field(min_length=1, max_length=500)
    choices: list[str] = Field(min_length=2, max_length=6)
    correct_index: int = Field(ge=0, le=5)
    time_limit_seconds: int = Field(default=20, ge=5, le=300)
    explanation: str | None = Field(default=None, max_length=1000)


class AddQuestionsRequest(BaseModel):
    questions: list[QuestionInput] = Field(min_length=1, max_length=100)


class SessionAdmin(BaseModel):
    id: uuid.UUID
    quiz_id: uuid.UUID
    quiz_title: str
    join_code: str
    status: str
    question_count: int
    current_question_index: int
    participant_count: int
    bot_count: int
    created_at: dt.datetime
    started_at: dt.datetime | None = None
    ended_at: dt.datetime | None = None


class AddBotsRequest(BaseModel):
    count: int = Field(default=5, ge=1, le=50)
    # 0.0 always wrong, 1.0 always right. The default spread produces a leaderboard that
    # actually moves rather than one that settles immediately.
    accuracy: float = Field(default=0.7, ge=0.0, le=1.0)
    think_seconds: float = Field(default=3.0, ge=0.1, le=60.0)


class AddBotsResponse(BaseModel):
    added: int
    total_bots: int
    names: list[str]
