"""Schemas for AI quiz generation (docs/10 §3)."""

from __future__ import annotations

from pydantic import BaseModel, Field


class GeneratedQuestion(BaseModel):
    """One question as the model produces it.

    Note what is asked for: **`correct_answer` is the answer TEXT, not an index.**

    That is deliberate, and it is the most important decision in this file. Asking a model for
    an index invites two failure modes at once — off-by-one errors, and a strong bias toward
    emitting 0. Asking for the text sidesteps both: the model names the answer it means, and the
    server shuffles the options and computes the index itself (`_validate` in
    `services/quiz_generation.py`). Position bias becomes structurally impossible rather than
    something we hope the prompt discourages.
    """

    prompt: str = Field(description="The question text. One clear question, no preamble.")
    choices: list[str] = Field(
        description="Between 2 and 6 answer options. Exactly one is correct.",
        min_length=2,
        max_length=6,
    )
    correct_answer: str = Field(
        description="The correct option, copied EXACTLY as it appears in choices."
    )
    explanation: str = Field(
        description="One or two sentences explaining why that answer is right."
    )


class GeneratedQuiz(BaseModel):
    """A full generated quiz, as returned by the author node."""

    title: str = Field(description="A short, specific quiz title.")
    description: str = Field(description="One sentence describing what the quiz covers.")
    questions: list[GeneratedQuestion]


# ── API request / response ──────────────────────────────────────────────────────────────────


class GenerateQuizRequest(BaseModel):
    topic: str = Field(
        min_length=3,
        max_length=200,
        description="What the quiz should cover, e.g. 'phrasal verbs for business email'.",
    )
    question_count: int = Field(default=10, ge=1, le=20)
    difficulty: str = Field(default="intermediate")
    choice_count: int = Field(default=4, ge=2, le=6)
    time_limit_seconds: int = Field(default=20, ge=5, le=120)
    language_note: str | None = Field(
        default=None,
        max_length=500,
        description="Optional extra steer, e.g. 'learners are Indonesian speakers'.",
    )


class GenerationWarning(BaseModel):
    """A question the validator repaired or discarded, and why.

    Surfaced to the admin rather than swallowed: a generation that silently drops half its
    output looks identical to one that worked (docs/10 §3.3).
    """

    prompt: str
    issue: str
    action: str  # "dropped" | "repaired"


class GenerateQuizResponse(BaseModel):
    quiz_id: str
    title: str
    description: str | None
    question_count: int
    requested_count: int
    warnings: list[GenerationWarning]
    model: str
