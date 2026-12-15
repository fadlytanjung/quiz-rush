"""add participants.is_bot

Simulated participants (docs/10 §4) are real rows — they hold real scores and appear on the
leaderboard, because a bot that did not would prove nothing about the leaderboard. The flag
exists so the UI can mark them and so any future analytics can exclude them.

Revision ID: 0006_is_bot
Revises: 0005_answers
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0006_is_bot"
down_revision = "0005_answers"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "participants",
        sa.Column("is_bot", sa.Boolean(), nullable=False, server_default="false"),
    )


def downgrade() -> None:
    op.drop_column("participants", "is_bot")
