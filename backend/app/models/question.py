"""`questions` — one item in a quiz.

`correct_index` never leaves the server until a question closes. The public schema
(`schemas/quiz.py::QuestionPublic`) simply does not have the field, so it cannot leak by
accident — a stronger guarantee than remembering to strip it (docs/04 §4.3).
"""

from __future__ import annotations

import uuid
from typing import TYPE_CHECKING

from sqlalchemy import CheckConstraint, Integer, Text, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, fk_column, pk_column

if TYPE_CHECKING:
    from app.models.quiz import Quiz


class Question(Base):
    __tablename__ = "questions"
    __table_args__ = (
        # Deterministic order — no ambiguity about what "the next question" is.
        UniqueConstraint("quiz_id", "position", name="uq_questions_quiz_position"),
        CheckConstraint(
            "jsonb_array_length(choices) BETWEEN 2 AND 6", name="ck_questions_choice_count"
        ),
        # The schema makes an out-of-range answer key impossible, so the scorer never has to
        # defend against one.
        CheckConstraint(
            "correct_index >= 0 AND correct_index < jsonb_array_length(choices)",
            name="ck_questions_correct_index_in_range",
        ),
        CheckConstraint("time_limit_seconds > 0", name="ck_questions_time_limit_positive"),
    )

    id: Mapped[uuid.UUID] = pk_column()
    quiz_id: Mapped[uuid.UUID] = fk_column("quizzes.id", nullable=False, index=True)

    position: Mapped[int] = mapped_column(Integer, nullable=False)
    prompt: Mapped[str] = mapped_column(Text, nullable=False)
    # Read as a unit, never queried individually, never joined — a child table would buy
    # nothing and cost a join on the hot path (docs/03 §2.2).
    choices: Mapped[list[str]] = mapped_column(JSONB, nullable=False)
    correct_index: Mapped[int] = mapped_column(Integer, nullable=False)
    time_limit_seconds: Mapped[int] = mapped_column(Integer, nullable=False, default=20)
    explanation: Mapped[str | None] = mapped_column(Text, nullable=True)

    quiz: Mapped[Quiz] = relationship(back_populates="questions")
