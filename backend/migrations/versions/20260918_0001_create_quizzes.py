"""create quizzes

Revision ID: 0001_quizzes
Revises:
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0001_quizzes"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "quizzes",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        # Scoring parameters live with the content, not in config — a session must score
        # consistently even if server defaults change mid-run (docs/03 §2.1).
        sa.Column("base_points", sa.Integer(), nullable=False, server_default="100"),
        sa.Column("speed_bonus_max", sa.Integer(), nullable=False, server_default="50"),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
    )


def downgrade() -> None:
    op.drop_table("quizzes")
