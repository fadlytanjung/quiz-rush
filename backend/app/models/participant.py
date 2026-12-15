"""`participants` — one learner in one session."""

from __future__ import annotations

import datetime as dt
import uuid
from typing import TYPE_CHECKING

from sqlalchemy import Boolean, DateTime, Index, Integer, Text, func, text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, fk_column, pk_column

if TYPE_CHECKING:
    from app.models.session import QuizSession


class Participant(Base):
    __tablename__ = "participants"
    __table_args__ = (
        # Case-insensitive uniqueness per session: "alex" and "Alex" must not both appear on one
        # leaderboard. A functional index, so the database enforces it rather than a service
        # remembering to lower() before it checks.
        Index(
            "uq_participants_session_name_ci",
            "session_id",
            text("lower(display_name)"),
            unique=True,
        ),
        # Covering index for the Postgres leaderboard path — both the Redis-rebuild source and
        # the degraded-mode fallback read exactly this order (docs/03 §2.4).
        Index(
            "ix_participants_leaderboard",
            "session_id",
            text("score DESC"),
            text("last_scored_at ASC"),
        ),
    )

    id: Mapped[uuid.UUID] = pk_column()
    session_id: Mapped[uuid.UUID] = fk_column("quiz_sessions.id", nullable=False)

    display_name: Mapped[str] = mapped_column(Text, nullable=False)

    # Durable truth. Redis mirrors this; it is written in the SAME transaction as the answer
    # row, so it cannot drift from SUM(answers.points_awarded) (docs/03 §3.1).
    score: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    correct_count: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    answered_count: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )

    # The tie-break key: on equal scores, whoever got there first ranks higher (F5 AC-3).
    last_scored_at: Mapped[dt.datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    # Simulated participant (docs/10 §4). A real row with a real score — the flag only marks
    # it for the UI and for excluding bots from analytics.
    is_bot: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false"
    )

    joined_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    last_seen_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    session: Mapped[QuizSession] = relationship(back_populates="participants")
