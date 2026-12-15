"""`answers` — the append-only record of what happened.

This table is the audit log that makes every score reconstructible, and it carries the single
constraint that makes scoring exactly-once.
"""

from __future__ import annotations

import datetime as dt
import uuid

from sqlalchemy import Boolean, Index, Integer, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, created_at_column, fk_column, pk_column


class Answer(Base):
    __tablename__ = "answers"
    __table_args__ = (
        # ─────────────────────────────────────────────────────────────────────────────────────
        # The entire exactly-once guarantee (F4 AC-3, AC-4), in one line.
        #
        # The service layer does NOT do "SELECT then INSERT" — that races under concurrency, and
        # two retries from one flaky phone would both find nothing and both insert. It inserts
        # and catches IntegrityError, so the database decides the winner. Two concurrent
        # submissions produce exactly one row and two identical responses.
        # ─────────────────────────────────────────────────────────────────────────────────────
        UniqueConstraint("participant_id", "question_id", name="uq_answers_participant_question"),
        # Per-question answer distribution for the host console, after a question closes.
        Index("ix_answers_session_question", "session_id", "question_id"),
    )

    id: Mapped[uuid.UUID] = pk_column()
    # Denormalised from the participant so session-wide analytics need no join.
    session_id: Mapped[uuid.UUID] = fk_column("quiz_sessions.id", nullable=False)
    participant_id: Mapped[uuid.UUID] = fk_column("participants.id", nullable=False)
    question_id: Mapped[uuid.UUID] = fk_column("questions.id", nullable=False)

    choice_index: Mapped[int] = mapped_column(Integer, nullable=False)
    is_correct: Mapped[bool] = mapped_column(Boolean, nullable=False)
    points_awarded: Mapped[int] = mapped_column(Integer, nullable=False)
    # Server receipt minus `question_started_at`. Never client-supplied (ADR-002).
    elapsed_ms: Mapped[int] = mapped_column(Integer, nullable=False)
    is_late: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false"
    )

    created_at: Mapped[dt.datetime] = created_at_column()
