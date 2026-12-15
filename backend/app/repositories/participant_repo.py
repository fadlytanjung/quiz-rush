"""Participant data access."""

from __future__ import annotations

import uuid

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import name_taken
from app.db.base import utcnow
from app.models import Participant


class ParticipantRepo:
    def __init__(self, session: AsyncSession) -> None:
        self.s = session

    async def get(self, participant_id: uuid.UUID) -> Participant | None:
        return await self.s.get(Participant, participant_id)

    async def create(
        self, session_id: uuid.UUID, display_name: str, *, is_bot: bool = False
    ) -> Participant:
        """Insert, letting the database arbitrate the name collision.

        Same argument as `answer_repo.record` — a "SELECT then INSERT" would race two
        simultaneous joiners of the same name past each other. The functional unique index
        `(session_id, lower(display_name))` decides, and we translate its error (F1 AC-4).
        """
        participant = Participant(session_id=session_id, display_name=display_name, is_bot=is_bot)
        self.s.add(participant)
        try:
            await self.s.flush()
        except IntegrityError as exc:
            await self.s.rollback()
            raise name_taken() from exc
        return participant

    async def list_for_session(self, session_id: uuid.UUID) -> list[Participant]:
        """Ordered exactly as the leaderboard orders.

        This is both the Redis-rebuild source and the degraded-mode read path, so the ordering
        must match the ZSET's composite ordering: score descending, then earliest scorer first
        (F5 AC-6, AC-7). NULLs last puts participants who have never scored below those who
        have — a participant on 0 who has answered nothing ranks under one who scored 0 by
        answering wrong, which is the intuitive reading.
        """
        q = (
            select(Participant)
            .where(Participant.session_id == session_id)
            .order_by(
                Participant.score.desc(),
                Participant.last_scored_at.asc().nullslast(),
                Participant.joined_at.asc(),
            )
        )
        return list((await self.s.scalars(q)).all())

    async def count(self, session_id: uuid.UUID) -> int:
        q = (
            select(func.count())
            .select_from(Participant)
            .where(Participant.session_id == session_id)
        )
        return int((await self.s.scalar(q)) or 0)

    async def touch(self, participant: Participant) -> None:
        participant.last_seen_at = utcnow()
        await self.s.flush()

    async def apply_award(
        self, participant: Participant, *, points: int, correct: bool
    ) -> Participant:
        """Apply one answer's result to the running totals.

        Called inside the same transaction as the answer insert, which is what keeps the
        invariant `score == SUM(answers.points_awarded)` true at every commit boundary
        (docs/03 §3.1). `last_scored_at` only moves when points are actually awarded — it is the
        leaderboard tiebreak, and a wrong answer must not reorder anyone.
        """
        participant.answered_count += 1
        if correct:
            participant.correct_count += 1
        if points > 0:
            participant.score += points
            participant.last_scored_at = utcnow()
        await self.s.flush()
        return participant
