"""create questions

Revision ID: 0002_questions
Revises: 0001_quizzes
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0002_questions"
down_revision = "0001_quizzes"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "questions",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "quiz_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("quizzes.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("prompt", sa.Text(), nullable=False),
        sa.Column("choices", postgresql.JSONB(), nullable=False),
        sa.Column("correct_index", sa.Integer(), nullable=False),
        sa.Column("time_limit_seconds", sa.Integer(), nullable=False, server_default="20"),
        sa.Column("explanation", sa.Text(), nullable=True),
        # Deterministic ordering — no ambiguity about what "the next question" is.
        sa.UniqueConstraint("quiz_id", "position", name="uq_questions_quiz_position"),
        sa.CheckConstraint(
            "jsonb_array_length(choices) BETWEEN 2 AND 6", name="ck_questions_choice_count"
        ),
        # The schema makes an out-of-range answer key impossible, so the scorer never has to
        # defend against one.
        sa.CheckConstraint(
            "correct_index >= 0 AND correct_index < jsonb_array_length(choices)",
            name="ck_questions_correct_index_in_range",
        ),
        sa.CheckConstraint("time_limit_seconds > 0", name="ck_questions_time_limit_positive"),
    )
    op.create_index("ix_questions_quiz_id", "questions", ["quiz_id"])


def downgrade() -> None:
    op.drop_index("ix_questions_quiz_id", table_name="questions")
    op.drop_table("questions")
