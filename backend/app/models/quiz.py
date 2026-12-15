"""`quizzes` — reusable content. Authored once, run as many sessions."""

from __future__ import annotations

import datetime as dt
import uuid
from typing import TYPE_CHECKING

from sqlalchemy import Integer, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, created_at_column, pk_column

if TYPE_CHECKING:
    from app.models.question import Question


class Quiz(Base):
    __tablename__ = "quizzes"

    id: Mapped[uuid.UUID] = pk_column()
    title: Mapped[str] = mapped_column(Text, nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)

    # Scoring parameters live on the quiz, not in config: they are content decisions, and a
    # session must keep scoring consistently even if server defaults change mid-run (docs/03 §2.1).
    base_points: Mapped[int] = mapped_column(Integer, nullable=False, default=100)
    speed_bonus_max: Mapped[int] = mapped_column(Integer, nullable=False, default=50)

    created_at: Mapped[dt.datetime] = created_at_column()

    questions: Mapped[list[Question]] = relationship(
        back_populates="quiz",
        cascade="all, delete-orphan",
        order_by="Question.position",
        lazy="selectin",
    )
