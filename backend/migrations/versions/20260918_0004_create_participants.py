"""create participants

Revision ID: 0004_participants
Revises: 0003_quiz_sessions
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0004_participants"
down_revision = "0003_quiz_sessions"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "participants",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "session_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("quiz_sessions.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("display_name", sa.Text(), nullable=False),
        # A maintained aggregate, written in the same transaction as the answer row — so it
        # cannot drift from SUM(answers.points_awarded) (docs/03 §3.1).
        sa.Column("score", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("correct_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("answered_count", sa.Integer(), nullable=False, server_default="0"),
        # The leaderboard tiebreak: on equal scores, whoever got there first ranks higher.
        sa.Column("last_scored_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "joined_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.Column(
            "last_seen_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
    )
    # Case-insensitive uniqueness per session: "alex" and "Alex" must not both appear on one
    # leaderboard. A functional index, so the database enforces it rather than a service
    # remembering to lower() first (F1 AC-4).
    op.create_index(
        "uq_participants_session_name_ci",
        "participants",
        ["session_id", sa.text("lower(display_name)")],
        unique=True,
    )
    # Covering index for the Postgres leaderboard path — the Redis-rebuild source and the
    # degraded-mode fallback read exactly this order (docs/03 §2.4).
    op.create_index(
        "ix_participants_leaderboard",
        "participants",
        ["session_id", sa.text("score DESC"), sa.text("last_scored_at ASC")],
    )


def downgrade() -> None:
    op.drop_index("ix_participants_leaderboard", table_name="participants")
    op.drop_index("uq_participants_session_name_ci", table_name="participants")
    op.drop_table("participants")
