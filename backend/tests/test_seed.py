"""F9 — the demo seed."""

from __future__ import annotations

import pytest
from sqlalchemy import func, select

from app.models import Question, Quiz, QuizSession, SessionStatus
from scripts.seed import DEMO_CODE, DEMO_TITLE, QUESTIONS, seed


async def test_seed_idempotent(db, monkeypatch) -> None:
    """AC-1: running setup twice leaves one demo quiz and one open session.

    `make setup` runs the seed, and a reviewer re-running it must not end up with six sessions
    on six different codes.
    """
    import app.db.session as session_module

    # The script manages its own engine; point it at the test engine already in play.
    monkeypatch.setattr(session_module, "init_engine", lambda: None)
    monkeypatch.setattr(session_module, "dispose_engine", _noop)

    await seed()
    await seed()

    quizzes = (await db.scalars(select(Quiz).where(Quiz.title == DEMO_TITLE))).all()
    assert len(quizzes) == 1

    question_count = await db.scalar(
        select(func.count()).select_from(Question).where(Question.quiz_id == quizzes[0].id)
    )
    assert question_count == len(QUESTIONS)

    live = (
        await db.scalars(
            select(QuizSession).where(
                QuizSession.join_code == DEMO_CODE,
                QuizSession.status != SessionStatus.ENDED,
            )
        )
    ).all()
    assert len(live) == 1


async def _noop() -> None:
    return None


def test_seed_answers_are_not_all_the_same_index() -> None:
    """A demo where the answer is always option A proves nothing about scoring."""
    indices = {correct for _, _, correct, _ in QUESTIONS}
    assert len(indices) >= 3, "seed answers are too predictable to demo scoring"


@pytest.mark.parametrize("prompt,choices,correct,explanation", QUESTIONS)
def test_seed_answer_keys_are_in_range(prompt, choices, correct, explanation) -> None:
    """The DB check constraint would reject these anyway — fail in a test, not in a migration."""
    assert 2 <= len(choices) <= 6
    assert 0 <= correct < len(choices)
    assert explanation
