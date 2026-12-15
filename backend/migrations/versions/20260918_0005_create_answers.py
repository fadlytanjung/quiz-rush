"""create answers

Revision ID: 0005_answers
Revises: 0004_participants
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0005_answers"
down_revision = "0004_participants"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "answers",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        # Denormalised from the participant so session-wide analytics need no join.
        sa.Column(
            "session_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("quiz_sessions.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "participant_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("participants.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "question_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("questions.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("choice_index", sa.Integer(), nullable=False),
        sa.Column("is_correct", sa.Boolean(), nullable=False),
        sa.Column("points_awarded", sa.Integer(), nullable=False),
        sa.Column("elapsed_ms", sa.Integer(), nullable=False),
        sa.Column("is_late", sa.Boolean(), nullable=False, server_default="false"),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        # ─────────────────────────────────────────────────────────────────────────────────────
        # The entire exactly-once scoring guarantee (F4 AC-3, AC-4), in one constraint.
        #
        # The service inserts with ON CONFLICT DO NOTHING rather than checking first, so two
        # concurrent retries from one flaky phone produce exactly one row and two identical
        # responses. Without this line, a check-then-insert race would double a participant's
        # score — the failure that would most damage the product's credibility.
        # ─────────────────────────────────────────────────────────────────────────────────────
        sa.UniqueConstraint(
            "participant_id", "question_id", name="uq_answers_participant_question"
        ),
    )
    # Per-question answer distribution for the host console, after a question closes.
    op.create_index("ix_answers_session_question", "answers", ["session_id", "question_id"])


def downgrade() -> None:
    op.drop_index("ix_answers_session_question", table_name="answers")
    op.drop_table("answers")
