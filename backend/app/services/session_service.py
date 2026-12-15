"""Session lifecycle and answer submission — the business rules (F1, F3, F4).

This is the only layer that decides anything. Routers parse and shape; repositories read and
write; everything in between lives here.
"""

from __future__ import annotations

import datetime as dt
import logging
import uuid

from sqlalchemy.ext.asyncio import AsyncSession

from app.core import errors, metrics
from app.core.config import Settings
from app.core.security import (
    generate_join_code,
    hash_host_token,
    mint_host_token,
    mint_participant_token,
    normalise_join_code,
    verify_host_token,
)
from app.db.base import utcnow
from app.models import AnswerOutcome, Participant, Question, QuizSession, SessionStatus
from app.realtime import protocol
from app.realtime.bus import EventBus
from app.repositories.answer_repo import AnswerRepo
from app.repositories.leaderboard_repo import LeaderboardStore
from app.repositories.participant_repo import ParticipantRepo
from app.repositories.quiz_repo import QuizRepo
from app.repositories.session_repo import SessionRepo
from app.schemas.quiz import (
    AnswerSnapshot,
    JoinResponse,
    LeaderboardFrame,
    ParticipantPublic,
    QuestionAdminView,
    QuestionPublic,
    SessionPublic,
)
from app.schemas.realtime import BusEventType
from app.services.leaderboard_service import LeaderboardService
from app.services.scoring import score_answer

log = logging.getLogger(__name__)


class AnswerOutcomeResult:
    """What `submit_answer` produced, in the shape the WS handler needs."""

    def __init__(self, frame: dict, score_changed: bool) -> None:
        self.frame = frame
        self.score_changed = score_changed


class SessionService:
    def __init__(
        self,
        session: AsyncSession,
        *,
        settings: Settings,
        store: LeaderboardStore,
        bus: EventBus,
    ) -> None:
        self.s = session
        self.settings = settings
        self.bus = bus
        self.sessions = SessionRepo(session)
        self.quizzes = QuizRepo(session)
        self.participants = ParticipantRepo(session)
        self.answers = AnswerRepo(session)
        self.leaderboard = LeaderboardService(session, store, settings)

    # ── creation ────────────────────────────────────────────────────────────────────────────

    async def create_session(
        self, quiz_id: uuid.UUID, max_participants: int | None
    ) -> tuple[QuizSession, str]:
        quiz = await self.quizzes.get(quiz_id)
        if quiz is None:
            raise errors.session_not_found("No quiz with that id.")
        if not await self.quizzes.count_questions(quiz_id):
            raise errors.invalid_state("That quiz has no questions.")

        host_token = mint_host_token()
        quiz_session = QuizSession(
            quiz_id=quiz_id,
            join_code=await self._unique_join_code(),
            status=SessionStatus.LOBBY,
            host_token_hash=hash_host_token(host_token),
            max_participants=max_participants or self.settings.default_max_participants,
        )
        await self.sessions.add(quiz_session)
        await self.s.commit()
        await self.s.refresh(quiz_session)
        return quiz_session, host_token

    async def _unique_join_code(self) -> str:
        """Generate a code not currently held by a live session.

        The partial unique index is the real guarantee; this loop just avoids losing the race
        often. Ten attempts against an 887M-code space with a handful of live sessions is beyond
        sufficient — and on the (impossible) exhaustion we fail loudly rather than silently
        reusing a code.
        """
        for _ in range(10):
            code = generate_join_code()
            if not await self.sessions.code_in_use(code):
                return code
        raise errors.invalid_state("Could not allocate a join code. Try again.")

    # ── joining (F1) ────────────────────────────────────────────────────────────────────────

    async def join(self, join_code: str, display_name: str) -> JoinResponse:
        code = normalise_join_code(join_code)
        name = display_name.strip()
        if not name or len(name) > self.settings.max_display_name_length:
            raise errors.validation_error(
                f"Pick a name between 1 and {self.settings.max_display_name_length} characters."
            )
        if any(ch < " " for ch in name):
            raise errors.validation_error("That name contains invalid characters.")

        quiz_session = await self.sessions.get_by_code(code)
        if quiz_session is None:
            # Distinguish "never existed" from "already finished" — a learner typing a code from
            # yesterday deserves the accurate message (F1 AC-2, AC-3).
            if await self.sessions.get_any_by_code(code) is not None:
                raise errors.session_ended()
            raise errors.session_not_found()

        count = await self.sessions.participant_count(quiz_session.id)
        if count >= quiz_session.max_participants:
            metrics.connections_total.labels("rejected_full").inc()
            raise errors.session_full(quiz_session.max_participants)

        participant = await self.participants.create(quiz_session.id, name)
        await self.s.commit()
        await self.s.refresh(participant)

        await self.leaderboard.sync_participant(quiz_session, participant)
        metrics.participants_joined.inc()

        question = await self._current_question(quiz_session)
        frame = await self.leaderboard.frame_for(quiz_session, participant.id)

        await self.bus.publish(
            {
                "type": BusEventType.PARTICIPANT_JOINED,
                "session_id": str(quiz_session.id),
                "frame": protocol.participant_joined(participant.id, name, count + 1),
            }
        )

        return JoinResponse(
            participant=self.participant_public(participant),
            participant_token=mint_participant_token(
                participant.id, quiz_session.id, self.settings
            ),
            session=await self.session_public(quiz_session),
            question=protocol.question_public(question) if question else None,
            leaderboard=frame,
        )

    # ── lifecycle (F3) ──────────────────────────────────────────────────────────────────────

    async def start(
        self, session_id: uuid.UUID, host_token: str | None, *, as_admin: bool = False
    ) -> QuizSession:
        quiz_session = await self.authorise_host(session_id, host_token, as_admin=as_admin)
        # An ended session is not "already started" — it is over, and the host needs to create a
        # new one. Collapsing both into one message sent hosts looking for a Stop button that
        # does not exist.
        if quiz_session.is_ended:
            raise errors.session_ended()
        if quiz_session.status != SessionStatus.LOBBY:
            # Never re-open question 0 on an active session — it would reset the clock for
            # everyone mid-question and hand a second chance to whoever had not answered yet.
            raise errors.invalid_state("This session has already started.")

        question = await self.quizzes.question_at(quiz_session.quiz_id, 0)
        if question is None:
            raise errors.invalid_state("That quiz has no questions.")

        now = utcnow()
        await self.sessions.set_state(
            quiz_session,
            status=SessionStatus.ACTIVE,
            current_question_index=0,
            question_started_at=now,
            started_at=now,
        )
        await self.s.commit()
        metrics.sessions_started.inc()
        await self._publish_question_started(quiz_session, question, now)
        return quiz_session

    async def next_question(
        self, session_id: uuid.UUID, host_token: str | None, *, as_admin: bool = False
    ) -> QuizSession:
        quiz_session = await self.authorise_host(session_id, host_token, as_admin=as_admin)
        if quiz_session.status != SessionStatus.ACTIVE:
            raise errors.invalid_state("This session is not running.")

        closing = await self.quizzes.question_at(
            quiz_session.quiz_id, quiz_session.current_question_index
        )
        if closing is not None:
            await self._publish_question_ended(quiz_session, closing)

        next_index = quiz_session.current_question_index + 1
        question = await self.quizzes.question_at(quiz_session.quiz_id, next_index)
        if question is None:
            # Past the last question, `next` ends the session (F3 AC-3) — so a host never has to
            # remember how many questions a quiz had.
            return await self._end(quiz_session)

        now = utcnow()
        await self.sessions.set_state(
            quiz_session, current_question_index=next_index, question_started_at=now
        )
        await self.s.commit()
        await self._publish_question_started(quiz_session, question, now)
        return quiz_session

    async def end(
        self, session_id: uuid.UUID, host_token: str | None, *, as_admin: bool = False
    ) -> QuizSession:
        quiz_session = await self.authorise_host(session_id, host_token, as_admin=as_admin)
        if quiz_session.is_ended:
            return quiz_session
        return await self._end(quiz_session)

    async def _end(self, quiz_session: QuizSession) -> QuizSession:
        await self.sessions.set_state(quiz_session, status=SessionStatus.ENDED, ended_at=utcnow())
        await self.s.commit()
        metrics.sessions_ended.inc()

        final = await self.leaderboard.final_frame(quiz_session)
        await self.bus.publish(
            {
                "type": BusEventType.SESSION_ENDED,
                "session_id": str(quiz_session.id),
                "frame": protocol.session_ended(final),
            }
        )
        return quiz_session

    # ── answering (F4) ──────────────────────────────────────────────────────────────────────

    async def submit_answer(
        self,
        *,
        participant_id: uuid.UUID,
        session_id: uuid.UUID,
        question_id: uuid.UUID,
        choice_index: int,
        client_msg_id: str | None,
        received_at: dt.datetime,
    ) -> AnswerOutcomeResult:
        """Score and record one answer.

        `received_at` is stamped by the WS handler the instant the frame arrives, and threaded
        through rather than read here — so the measured latency is the participant's, not the
        service's queueing (ADR-002).
        """
        with metrics.scoring_duration.time():
            quiz_session = await self.sessions.get(session_id)
            if quiz_session is None:
                raise errors.session_not_found()
            if quiz_session.is_ended:
                raise errors.session_ended()
            if not quiz_session.is_active or quiz_session.question_started_at is None:
                raise errors.question_not_active()

            question = await self.quizzes.question_at(
                quiz_session.quiz_id, quiz_session.current_question_index
            )
            # Answers are only accepted for the question that is open right now (F4 AC-5). The
            # id must match, so a client that lagged a question behind is told plainly rather
            # than having its answer applied to the wrong item.
            if question is None or question.id != question_id:
                metrics.answers_total.labels(AnswerOutcome.REJECTED).inc()
                raise errors.question_not_active()

            if not 0 <= choice_index < len(question.choices):
                metrics.answers_total.labels(AnswerOutcome.REJECTED).inc()
                raise errors.validation_error("That choice does not exist for this question.")

            participant = await self.participants.get(participant_id)
            if participant is None or participant.session_id != session_id:
                raise errors.unauthenticated()

            elapsed_ms = int(
                (received_at - quiz_session.question_started_at).total_seconds() * 1000
            )
            result = score_answer(
                choice_index=choice_index,
                correct_index=question.correct_index,
                elapsed_ms=elapsed_ms,
                time_limit_seconds=question.time_limit_seconds,
                base_points=quiz_session.quiz.base_points,
                speed_bonus_max=quiz_session.quiz.speed_bonus_max,
            )

            answer, created = await self.answers.record(
                session_id=session_id,
                participant_id=participant_id,
                question_id=question_id,
                choice_index=choice_index,
                is_correct=result.is_correct,
                points_awarded=result.points,
                elapsed_ms=elapsed_ms,
                is_late=result.is_late,
            )

            # Snapshot the answer into plain values BEFORE any transaction boundary.
            #
            # A commit or rollback expires every ORM object in the session, so reading
            # `answer.points_awarded` afterwards would trigger a lazy reload — which is sync I/O
            # in an async context and raises MissingGreenlet. It bit the duplicate path first,
            # which is exactly the flaky-connection retry path we are here to make safe.
            awarded = answer.points_awarded
            was_correct = answer.is_correct
            stored_choice = answer.choice_index
            stored_elapsed = answer.elapsed_ms
            was_late = answer.is_late

            if created:
                # Same transaction as the answer insert, so `score == SUM(points_awarded)` holds
                # at every commit boundary (docs/03 §3.1).
                await self.participants.apply_award(
                    participant, points=awarded, correct=was_correct
                )
                await self.s.commit()
                metrics.answers_total.labels(
                    AnswerOutcome.LATE if was_late else AnswerOutcome.SCORED
                ).inc()
            else:
                # A duplicate is not an error — it is a retry from a flaky connection, and the
                # right response is the original result, unchanged (F4 AC-3).
                #
                # `ON CONFLICT DO NOTHING` left the transaction healthy, so we commit (a no-op
                # write-wise) rather than roll back: with `expire_on_commit=False` that keeps
                # `participant` loaded, where a rollback would expire it and strand the frame.
                await self.s.commit()

                # Then RE-READ the participant. Under concurrent retries this transaction loaded
                # the row before the winning submission committed its award, so our copy of
                # `score` can be stale — and a duplicate would report a total lower than the one
                # the participant actually has. Caught by
                # `test_concurrent_duplicate_submits`, which asserts all eight responses agree.
                await self.s.refresh(participant)
                metrics.answers_total.labels(AnswerOutcome.DUPLICATE).inc()

            total_score = participant.score

            frame = protocol.answer_result(
                question_id=question_id,
                choice_index=stored_choice,
                correct=was_correct,
                correct_index=question.correct_index,
                points_awarded=awarded,
                total_score=total_score,
                elapsed_ms=stored_elapsed,
                is_late=was_late,
                duplicate=not created,
                client_msg_id=client_msg_id,
            )

        score_changed = created and awarded > 0
        if created:
            await self.leaderboard.sync_participant(quiz_session, participant)
            # Publish even for a zero-point answer: `answered_count` moved, and the host console
            # shows progress. The flush loop coalesces, so an extra dirty mark is nearly free.
            await self.bus.publish(
                {
                    "type": BusEventType.SCORE_CHANGED,
                    "session_id": str(session_id),
                    "participant_id": str(participant_id),
                }
            )

        log.info(
            "answer scored",
            extra={
                "session_id": str(session_id),
                "participant_id": str(participant_id),
                "question_index": question.position,
                "points_awarded": awarded,
                "elapsed_ms": stored_elapsed,
                "duplicate": not created,
            },
        )
        return AnswerOutcomeResult(frame, score_changed)

    # ── shared helpers ──────────────────────────────────────────────────────────────────────

    async def authorise_host(
        self, session_id: uuid.UUID, host_token: str | None, *, as_admin: bool = False
    ) -> QuizSession:
        """Authorise a lifecycle action on a session.

        Two independent paths, and neither weakens the other. `as_admin` is set only by the
        admin router, and only after the admin dependency has already verified an admin token —
        so an authenticated admin never needs the per-session host token, which was printed once
        and is probably in a tab they have since closed. The host-token path is unchanged for a
        host who is not an admin, and we still store only the token's hash (docs/03 §2.3).
        """
        quiz_session = await self.sessions.get(session_id)
        if quiz_session is None:
            raise errors.session_not_found()
        if as_admin:
            return quiz_session
        if not verify_host_token(host_token, quiz_session.host_token_hash):
            raise errors.forbidden()
        return quiz_session

    async def _current_question(self, quiz_session: QuizSession) -> Question | None:
        if not quiz_session.is_active or quiz_session.current_question_index < 0:
            return None
        return await self.quizzes.question_at(
            quiz_session.quiz_id, quiz_session.current_question_index
        )

    async def _publish_question_started(
        self, quiz_session: QuizSession, question: Question, started_at: dt.datetime
    ) -> None:
        deadline = started_at + dt.timedelta(seconds=question.time_limit_seconds)
        await self.bus.publish(
            {
                "type": BusEventType.QUESTION_STARTED,
                "session_id": str(quiz_session.id),
                "frame": protocol.question_started(
                    protocol.question_public(question), started_at, deadline
                ),
                # The host's variant carries the answer key. The hub routes it to host
                # connections only, so the player frame above is untouched by construction
                # (docs/11 §3).
                "host_frame": protocol.question_started_host(
                    protocol.question_admin_view(question), started_at, deadline
                ),
            }
        )

    async def _publish_question_ended(self, quiz_session: QuizSession, question: Question) -> None:
        distribution = await self.answers.distribution(
            quiz_session.id, question.id, len(question.choices)
        )
        frame = await self.leaderboard.frame_for(quiz_session, None)
        await self.bus.publish(
            {
                "type": BusEventType.QUESTION_ENDED,
                "session_id": str(quiz_session.id),
                "frame": protocol.question_ended(
                    question_id=question.id,
                    correct_index=question.correct_index,
                    explanation=question.explanation,
                    distribution=distribution,
                    leaderboard=frame,
                ),
            }
        )

    async def session_public(self, quiz_session: QuizSession) -> SessionPublic:
        return SessionPublic(
            id=quiz_session.id,
            quiz_id=quiz_session.quiz_id,
            quiz_title=quiz_session.quiz.title,
            join_code=quiz_session.join_code,
            status=quiz_session.status,
            question_count=await self.quizzes.count_questions(quiz_session.quiz_id),
            current_question_index=quiz_session.current_question_index,
            participant_count=await self.sessions.participant_count(quiz_session.id),
            question_started_at=quiz_session.question_started_at,
        )

    @staticmethod
    def participant_public(participant: Participant) -> ParticipantPublic:
        return ParticipantPublic(
            id=participant.id,
            display_name=participant.display_name,
            score=participant.score,
            correct_count=participant.correct_count,
        )

    async def snapshot_for(
        self, participant: Participant, quiz_session: QuizSession
    ) -> tuple[SessionPublic, QuestionPublic | None, bool, LeaderboardFrame]:
        """Everything the `joined` frame needs — also the resume payload (F6 AC-2).

        The stored answer comes back too. Without it a page reload showed locked choices with no
        selection and no feedback, which reads as "my answer was lost" even though the row was in
        the database the whole time (docs/11 §4).
        """
        question = await self._current_question(quiz_session)
        already_answered = False
        current_answer: AnswerSnapshot | None = None

        if question is not None:
            stored = await self.answers.get_for(participant.id, question.id)
            if stored is not None:
                already_answered = True
                current_answer = AnswerSnapshot(
                    question_id=question.id,
                    choice_index=stored.choice_index,
                    correct=stored.is_correct,
                    correct_index=question.correct_index,
                    points_awarded=stored.points_awarded,
                    is_late=stored.is_late,
                )

        frame = await self.leaderboard.frame_for(quiz_session, participant.id)
        return (
            await self.session_public(quiz_session),
            protocol.question_public(question) if question else None,
            already_answered,
            frame,
            current_answer,
        )

    async def host_snapshot(
        self, quiz_session: QuizSession
    ) -> tuple[
        SessionPublic,
        QuestionAdminView | None,
        dt.datetime | None,
        dt.datetime | None,
        LeaderboardFrame,
    ]:
        """Everything the `host_joined` frame needs, answer key included."""
        question = await self._current_question(quiz_session)
        started_at = quiz_session.question_started_at if question else None
        deadline = (
            started_at + dt.timedelta(seconds=question.time_limit_seconds)
            if question and started_at
            else None
        )
        return (
            await self.session_public(quiz_session),
            protocol.question_admin_view(question) if question else None,
            started_at,
            deadline,
            await self.leaderboard.frame_for(quiz_session, None),
        )

    async def session_by_code(self, join_code: str) -> QuizSession | None:
        return await self.sessions.get_by_code(normalise_join_code(join_code))
