"""Quiz session data access."""

from __future__ import annotations

import datetime as dt
import uuid

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.base import utcnow
from app.models import Participant, QuizSession, SessionStatus


class SessionRepo:
    def __init__(self, session: AsyncSession) -> None:
        self.s = session

    async def get(self, session_id: uuid.UUID) -> QuizSession | None:
        return await self.s.get(QuizSession, session_id)

    async def get_by_code(self, join_code: str) -> QuizSession | None:
        """Resolve a code to the one live session using it.

        A partial unique index guarantees at most one non-ended session per code, so the
        `status <> 'ended'` predicate here is what makes the lookup unambiguous — without it an
        old session could shadow the current one (docs/03 §2.3).
        """
        q = select(QuizSession).where(
            QuizSession.join_code == join_code,
            QuizSession.status != SessionStatus.ENDED,
        )
        return (await self.s.scalars(q)).first()

    async def get_any_by_code(self, join_code: str) -> QuizSession | None:
        """Including ended sessions — so a join can say `session_ended` rather than `not_found`."""
        q = (
            select(QuizSession)
            .where(QuizSession.join_code == join_code)
            .order_by(QuizSession.created_at.desc())
        )
        return (await self.s.scalars(q)).first()

    async def add(self, quiz_session: QuizSession) -> QuizSession:
        self.s.add(quiz_session)
        await self.s.flush()
        return quiz_session

    async def participant_count(self, session_id: uuid.UUID) -> int:
        q = (
            select(func.count())
            .select_from(Participant)
            .where(Participant.session_id == session_id)
        )
        return int((await self.s.scalar(q)) or 0)

    async def set_state(
        self,
        quiz_session: QuizSession,
        *,
        status: str | None = None,
        current_question_index: int | None = None,
        question_started_at: dt.datetime | None = None,
        started_at: dt.datetime | None = None,
        ended_at: dt.datetime | None = None,
    ) -> QuizSession:
        if status is not None:
            quiz_session.status = status
        if current_question_index is not None:
            quiz_session.current_question_index = current_question_index
        if question_started_at is not None:
            quiz_session.question_started_at = question_started_at
        if started_at is not None:
            quiz_session.started_at = started_at
        if ended_at is not None:
            quiz_session.ended_at = ended_at
        await self.s.flush()
        return quiz_session

    async def code_in_use(self, join_code: str) -> bool:
        q = (
            select(func.count())
            .select_from(QuizSession)
            .where(
                QuizSession.join_code == join_code,
                QuizSession.status != SessionStatus.ENDED,
            )
        )
        return bool((await self.s.scalar(q)) or 0)

    async def touch(self, quiz_session: QuizSession) -> None:
        quiz_session.question_started_at = utcnow()
        await self.s.flush()
