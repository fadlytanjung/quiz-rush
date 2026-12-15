"""`quiz_sessions` — one live run of a quiz."""

from __future__ import annotations

import datetime as dt
import uuid
from typing import TYPE_CHECKING

from sqlalchemy import CheckConstraint, DateTime, Index, Integer, Text, text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, created_at_column, fk_column, pk_column
from app.models.enums import SessionStatus

if TYPE_CHECKING:
    from app.models.participant import Participant
    from app.models.quiz import Quiz


class QuizSession(Base):
    __tablename__ = "quiz_sessions"
    __table_args__ = (
        CheckConstraint("status IN ('lobby', 'active', 'ended')", name="ck_quiz_sessions_status"),
        # Join codes are unique among LIVE sessions only. An ended session releases its code back
        # into circulation — without the partial predicate a 6-character space would be
        # permanently consumed by history (docs/03 §2.3).
        Index(
            "uq_quiz_sessions_join_code_live",
            "join_code",
            unique=True,
            postgresql_where=text("status <> 'ended'"),
        ),
        Index("ix_quiz_sessions_status", "status"),
    )

    id: Mapped[uuid.UUID] = pk_column()
    quiz_id: Mapped[uuid.UUID] = fk_column("quizzes.id", nullable=False, index=True)

    join_code: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False, default=SessionStatus.LOBBY)

    # -1 means "not started". Kept in lockstep with `status` by the service layer (docs/03 §3.5).
    current_question_index: Mapped[int] = mapped_column(Integer, nullable=False, default=-1)
    # Server-stamped. The origin every speed bonus is measured from — a client timestamp here
    # would be a cheat vector (ADR-002).
    question_started_at: Mapped[dt.datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    # Only the hash. A database dump must not hand over control of every live session.
    host_token_hash: Mapped[str] = mapped_column(Text, nullable=False)
    max_participants: Mapped[int] = mapped_column(Integer, nullable=False, default=500)

    created_at: Mapped[dt.datetime] = created_at_column()
    started_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    ended_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    quiz: Mapped[Quiz] = relationship(lazy="selectin")
    participants: Mapped[list[Participant]] = relationship(
        back_populates="session", cascade="all, delete-orphan", lazy="noload"
    )

    @property
    def is_ended(self) -> bool:
        return self.status == SessionStatus.ENDED

    @property
    def is_active(self) -> bool:
        return self.status == SessionStatus.ACTIVE
