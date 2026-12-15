"""create quiz_sessions

Revision ID: 0003_quiz_sessions
Revises: 0002_questions
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0003_quiz_sessions"
down_revision = "0002_questions"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "quiz_sessions",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "quiz_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("quizzes.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("join_code", sa.Text(), nullable=False),
        sa.Column("status", sa.Text(), nullable=False, server_default="lobby"),
        sa.Column("current_question_index", sa.Integer(), nullable=False, server_default="-1"),
        # Server-stamped. Every speed bonus is measured from here (ADR-002).
        sa.Column("question_started_at", sa.DateTime(timezone=True), nullable=True),
        # Only the hash: a database dump must not hand over control of every live session.
        sa.Column("host_token_hash", sa.Text(), nullable=False),
        sa.Column("max_participants", sa.Integer(), nullable=False, server_default="500"),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("ended_at", sa.DateTime(timezone=True), nullable=True),
        # String + CheckConstraint, never a native PG enum — adding a value to a native enum is
        # a migration trap (docs/03).
        sa.CheckConstraint(
            "status IN ('lobby', 'active', 'ended')", name="ck_quiz_sessions_status"
        ),
    )
    op.create_index("ix_quiz_sessions_quiz_id", "quiz_sessions", ["quiz_id"])
    op.create_index("ix_quiz_sessions_status", "quiz_sessions", ["status"])
    # PARTIAL unique index: codes are unique among LIVE sessions only, so an ended session
    # releases its code back into circulation. A plain unique constraint would permanently
    # consume a 6-character space with history (docs/03 §2.3).
    op.create_index(
        "uq_quiz_sessions_join_code_live",
        "quiz_sessions",
        ["join_code"],
        unique=True,
        postgresql_where=sa.text("status <> 'ended'"),
    )


def downgrade() -> None:
    op.drop_index("uq_quiz_sessions_join_code_live", table_name="quiz_sessions")
    op.drop_index("ix_quiz_sessions_status", table_name="quiz_sessions")
    op.drop_index("ix_quiz_sessions_quiz_id", table_name="quiz_sessions")
    op.drop_table("quiz_sessions")
