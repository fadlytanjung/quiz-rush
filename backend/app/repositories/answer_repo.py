"""Answer data access — where the exactly-once guarantee is implemented."""

from __future__ import annotations

import uuid

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.ids import uuid7
from app.models import Answer


class AnswerRepo:
    def __init__(self, session: AsyncSession) -> None:
        self.s = session

    async def record(
        self,
        *,
        session_id: uuid.UUID,
        participant_id: uuid.UUID,
        question_id: uuid.UUID,
        choice_index: int,
        is_correct: bool,
        points_awarded: int,
        elapsed_ms: int,
        is_late: bool,
    ) -> tuple[Answer, bool]:
        """Insert an answer. Returns `(answer, created)`.

        ── The exactly-once path (F4 AC-3, AC-4) ────────────────────────────────────────────
        We do NOT check-then-insert. Two retries from one flaky phone, arriving concurrently,
        would both find no existing row and both insert — the classic TOCTOU race, and it would
        double a participant's score.

        Instead we insert with `ON CONFLICT DO NOTHING` against
        `uq_answers_participant_question`. Postgres arbitrates. Exactly one insert wins; the
        loser gets an empty `RETURNING`, reads the stored row, and replays it. Two concurrent
        submissions therefore produce one row and two identical responses.

        `ON CONFLICT DO NOTHING` rather than catching `IntegrityError`: a raised integrity error
        aborts the whole transaction, which would take the participant-total update down with
        it. Handling the conflict inside the statement keeps the transaction alive.
        """
        stmt = (
            pg_insert(Answer)
            .values(
                id=uuid7(),
                session_id=session_id,
                participant_id=participant_id,
                question_id=question_id,
                choice_index=choice_index,
                is_correct=is_correct,
                points_awarded=points_awarded,
                elapsed_ms=elapsed_ms,
                is_late=is_late,
            )
            .on_conflict_do_nothing(constraint="uq_answers_participant_question")
            .returning(Answer)
        )
        inserted = (await self.s.scalars(stmt)).first()
        if inserted is not None:
            return inserted, True

        existing = await self.get_for(participant_id, question_id)
        assert existing is not None, "conflict reported but no stored answer found"
        return existing, False

    async def get_for(self, participant_id: uuid.UUID, question_id: uuid.UUID) -> Answer | None:
        q = select(Answer).where(
            Answer.participant_id == participant_id,
            Answer.question_id == question_id,
        )
        return (await self.s.scalars(q)).first()

    async def distribution(
        self, session_id: uuid.UUID, question_id: uuid.UUID, choice_count: int
    ) -> list[int]:
        """Answers per choice index, for the host console after a question closes."""
        q = (
            select(Answer.choice_index, func.count())
            .where(Answer.session_id == session_id, Answer.question_id == question_id)
            .group_by(Answer.choice_index)
        )
        counts = [0] * choice_count
        for index, total in (await self.s.execute(q)).all():
            if 0 <= index < choice_count:
                counts[index] = int(total)
        return counts

    async def answered_count(self, session_id: uuid.UUID, question_id: uuid.UUID) -> int:
        q = (
            select(func.count())
            .select_from(Answer)
            .where(Answer.session_id == session_id, Answer.question_id == question_id)
        )
        return int((await self.s.scalar(q)) or 0)

    async def score_drift(self, session_id: uuid.UUID) -> list[tuple[uuid.UUID, int, int]]:
        """Participants whose stored score disagrees with the sum of their awards.

        The invariant check from docs/06 §5. Zero rows is the only acceptable result — a
        non-empty list means a scoring bug is live and users are being shown wrong numbers.
        Asserted at the end of the scoring tests and exposed as `make verify-session`.
        """
        from app.models import Participant

        computed = func.coalesce(func.sum(Answer.points_awarded), 0)
        q = (
            select(Participant.id, Participant.score, computed)
            .outerjoin(Answer, Answer.participant_id == Participant.id)
            .where(Participant.session_id == session_id)
            .group_by(Participant.id, Participant.score)
            .having(Participant.score != computed)
        )
        return [(row[0], int(row[1]), int(row[2])) for row in (await self.s.execute(q)).all()]
