"""F4 — scoring. The correctness core.

Named for the acceptance criteria in docs/02 §F4, so a failure names the broken requirement
rather than the broken function.
"""

from __future__ import annotations

import asyncio
import datetime as dt

import pytest

from app.core.errors import AppError
from app.db.base import utcnow
from app.models import SessionStatus
from app.repositories.answer_repo import AnswerRepo
from app.repositories.leaderboard_repo import MemoryLeaderboardStore
from app.services.scoring import score_answer
from app.services.session_service import SessionService
from tests.conftest import make_quiz, make_session

# ── AC-1, AC-2: the arithmetic (pure, no I/O) ───────────────────────────────────────────────


def test_correct_and_incorrect() -> None:
    """AC-1: a correct answer earns base + bonus; an incorrect one earns nothing."""
    correct = score_answer(
        choice_index=2,
        correct_index=2,
        elapsed_ms=0,
        time_limit_seconds=20,
        base_points=100,
        speed_bonus_max=50,
    )
    assert correct.is_correct is True
    assert correct.points == 150  # instant answer earns the full bonus

    wrong = score_answer(
        choice_index=1,
        correct_index=2,
        elapsed_ms=0,
        time_limit_seconds=20,
        base_points=100,
        speed_bonus_max=50,
    )
    assert wrong.is_correct is False
    assert wrong.points == 0


@pytest.mark.parametrize(
    ("elapsed_ms", "expected"),
    [
        (0, 150),  # instant
        (5_000, 138),  # 25% elapsed -> 75% of a 50 bonus = 37.5 -> 38
        (10_000, 125),  # half way
        (20_000, 100),  # exactly at the buzzer: bonus gone, base kept
    ],
)
def test_speed_bonus_decay(elapsed_ms: int, expected: int) -> None:
    """AC-2: the bonus decays linearly from full at t=0 to zero at the time limit."""
    result = score_answer(
        choice_index=0,
        correct_index=0,
        elapsed_ms=elapsed_ms,
        time_limit_seconds=20,
        base_points=100,
        speed_bonus_max=50,
    )
    assert result.points == expected


def test_late_answer_scores_zero() -> None:
    """AC-6: past the deadline scores zero and is flagged late — but is still recorded."""
    result = score_answer(
        choice_index=0,
        correct_index=0,
        elapsed_ms=20_001,
        time_limit_seconds=20,
        base_points=100,
        speed_bonus_max=50,
    )
    assert result.is_late is True
    assert result.points == 0
    # Still marked correct: the learner knew the answer, they were just too slow. The
    # distinction matters for `correct_count` and for any future analytics.
    assert result.is_correct is True


def test_negative_elapsed_is_clamped() -> None:
    """Clock skew between the stamp and the receipt must not manufacture a bonus."""
    result = score_answer(
        choice_index=0,
        correct_index=0,
        elapsed_ms=-500,
        time_limit_seconds=20,
        base_points=100,
        speed_bonus_max=50,
    )
    assert result.points == 150


# ── AC-3, AC-4: idempotency. The tests that matter most. ────────────────────────────────────


async def _live_session(db, *, time_limit: int = 20):
    quiz = await make_quiz(db, questions=3, time_limit=time_limit)
    quiz_session, host_token = await make_session(db, quiz, status=SessionStatus.ACTIVE)
    quiz_session.current_question_index = 0
    quiz_session.question_started_at = utcnow()
    await db.commit()
    return quiz, quiz_session, host_token


def _service(db, settings):
    from app.providers.pubsub import InProcessPubSub
    from app.realtime.bus import EventBus

    return SessionService(
        db, settings=settings, store=MemoryLeaderboardStore(), bus=EventBus(InProcessPubSub())
    )


async def test_double_submit_is_idempotent(db, settings) -> None:
    """AC-3: the second submission returns the FIRST result, unchanged, and never re-scores."""
    quiz, quiz_session, _ = await _live_session(db)
    service = _service(db, settings)
    question = quiz.questions[0]

    participant = await service.participants.create(quiz_session.id, "Alex")
    await db.commit()

    first = await service.submit_answer(
        participant_id=participant.id,
        session_id=quiz_session.id,
        question_id=question.id,
        choice_index=question.correct_index,
        client_msg_id="a",
        received_at=utcnow(),
    )
    assert first.frame["correct"] is True
    assert first.frame["duplicate"] is False
    awarded = first.frame["points_awarded"]
    assert awarded > 0

    # The retry deliberately sends a DIFFERENT (wrong) choice. The stored answer must win: an
    # answer is final, so a resend cannot become a correction (docs/00 §3.2).
    wrong = (question.correct_index + 1) % 4
    second = await service.submit_answer(
        participant_id=participant.id,
        session_id=quiz_session.id,
        question_id=question.id,
        choice_index=wrong,
        client_msg_id="a-retry",
        received_at=utcnow(),
    )
    assert second.frame["duplicate"] is True
    assert second.frame["correct"] is True
    assert second.frame["choice_index"] == question.correct_index
    assert second.frame["points_awarded"] == awarded
    assert second.frame["total_score"] == awarded  # NOT doubled

    await db.refresh(participant)
    assert participant.score == awarded
    assert participant.answered_count == 1


@pytest.mark.slow
async def test_concurrent_duplicate_submits(db, engine, settings) -> None:
    """AC-4: N parallel identical submissions produce exactly one row and one score.

    This is the test that proves insert-and-catch beats check-then-insert. A
    `SELECT ... IF NOT EXISTS ... INSERT` implementation fails it immediately, which is the
    entire reason it exists (docs/08 §3).
    """
    from sqlalchemy.ext.asyncio import async_sessionmaker

    quiz, quiz_session, _ = await _live_session(db)
    service = _service(db, settings)
    participant = await service.participants.create(quiz_session.id, "Racer")
    await db.commit()
    question = quiz.questions[0]

    maker = async_sessionmaker(engine, expire_on_commit=False, autoflush=False)

    async def submit(n: int):
        # A separate session per task — a shared session would serialise the writes and the
        # race would never happen.
        async with maker() as own:
            svc = _service(own, settings)
            return await svc.submit_answer(
                participant_id=participant.id,
                session_id=quiz_session.id,
                question_id=question.id,
                choice_index=question.correct_index,
                client_msg_id=f"c{n}",
                received_at=utcnow(),
            )

    results = await asyncio.gather(*(submit(i) for i in range(8)), return_exceptions=True)
    ok = [r for r in results if not isinstance(r, BaseException)]
    assert len(ok) == 8, [r for r in results if isinstance(r, BaseException)]

    # Exactly one submission was the winner; the rest replayed it.
    created = [r for r in ok if r.frame["duplicate"] is False]
    assert len(created) == 1

    # And every response agrees on the score.
    totals = {r.frame["total_score"] for r in ok}
    assert len(totals) == 1

    await db.refresh(participant)
    assert participant.score == created[0].frame["points_awarded"]
    assert participant.answered_count == 1
    assert await AnswerRepo(db).answered_count(quiz_session.id, question.id) == 1


# ── AC-5, AC-8: rejection paths ─────────────────────────────────────────────────────────────


async def test_answer_wrong_question(db, settings) -> None:
    """AC-5: an answer for a question that is not open is rejected, not applied elsewhere."""
    quiz, quiz_session, _ = await _live_session(db)
    service = _service(db, settings)
    participant = await service.participants.create(quiz_session.id, "Alex")
    await db.commit()

    with pytest.raises(AppError) as exc:
        await service.submit_answer(
            participant_id=participant.id,
            session_id=quiz_session.id,
            question_id=quiz.questions[2].id,  # question 0 is the open one
            choice_index=0,
            client_msg_id=None,
            received_at=utcnow(),
        )
    assert exc.value.code == "question_not_active"


async def test_invalid_choice_index(db, settings) -> None:
    """AC-8: a choice outside the question's options is a validation error."""
    quiz, quiz_session, _ = await _live_session(db)
    service = _service(db, settings)
    participant = await service.participants.create(quiz_session.id, "Alex")
    await db.commit()

    with pytest.raises(AppError) as exc:
        await service.submit_answer(
            participant_id=participant.id,
            session_id=quiz_session.id,
            question_id=quiz.questions[0].id,
            choice_index=9,
            client_msg_id=None,
            received_at=utcnow(),
        )
    assert exc.value.code == "validation_error"


async def test_late_submission_records_zero(db, settings) -> None:
    """AC-6, end to end: a late answer is stored, scores nothing, and is flagged."""
    quiz, quiz_session, _ = await _live_session(db, time_limit=5)
    service = _service(db, settings)
    participant = await service.participants.create(quiz_session.id, "Slow")
    await db.commit()
    question = quiz.questions[0]

    result = await service.submit_answer(
        participant_id=participant.id,
        session_id=quiz_session.id,
        question_id=question.id,
        choice_index=question.correct_index,
        client_msg_id=None,
        # Well past the 5 s limit. The server's own stamp decides, not the client's claim.
        received_at=utcnow() + dt.timedelta(seconds=9),
    )
    assert result.frame["is_late"] is True
    assert result.frame["points_awarded"] == 0

    await db.refresh(participant)
    assert participant.score == 0
    assert participant.answered_count == 1


# ── AC-7: the invariant ─────────────────────────────────────────────────────────────────────


async def test_total_equals_sum_of_awards(db, settings) -> None:
    """AC-7: `participants.score` always equals the sum of that participant's awards.

    The invariant from docs/06 §5, asserted with the same query the production spot-check uses.
    Zero drift rows is the only acceptable result — drift means users are being shown wrong
    numbers, which is the one failure that would destroy trust in the product.
    """
    quiz, quiz_session, _ = await _live_session(db)
    service = _service(db, settings)

    names = ["Alex", "Sam", "Kim"]
    participants = []
    for name in names:
        participants.append(await service.participants.create(quiz_session.id, name))
    await db.commit()

    for index, question in enumerate(quiz.questions):
        quiz_session.current_question_index = index
        quiz_session.question_started_at = utcnow()
        await db.commit()
        for offset, participant in enumerate(participants):
            await service.submit_answer(
                participant_id=participant.id,
                session_id=quiz_session.id,
                question_id=question.id,
                # Some right, some wrong, deterministically.
                choice_index=(question.correct_index + offset) % 4,
                client_msg_id=None,
                received_at=utcnow(),
            )

    assert await AnswerRepo(db).score_drift(quiz_session.id) == []

    for participant in participants:
        await db.refresh(participant)
        assert participant.answered_count == len(quiz.questions)
