"""Seed the demo quiz and an open session (F9).

Idempotent: running it twice leaves one demo quiz and one open session. That matters because
`make setup` runs it, and a reviewer re-running setup should not end up with six sessions all
answering to different codes.

    uv run python -m scripts.seed
"""

from __future__ import annotations

import asyncio
import sys

from sqlalchemy import select

from app.core.config import get_settings
from app.core.security import hash_host_token, mint_host_token
from app.db.session import dispose_engine, init_engine, session_scope
from app.models import Question, Quiz, QuizSession, SessionStatus

DEMO_CODE = "DEMO01"
DEMO_TITLE = "Everyday English — Vocabulary Sprint"

# The correct index is deliberately spread across all four positions. A demo where the answer is
# always option A tells you nothing about whether scoring works — and anyone watching the video
# would notice.
QUESTIONS: list[tuple[str, list[str], int, str]] = [
    (
        "Which word means 'to postpone'?",
        ["deter", "defy", "defer", "define"],
        2,
        "To defer is to put something off until later. 'Deter' means to discourage.",
    ),
    (
        "She was _____ about the results — she expected the worst.",
        ["optimistic", "pessimistic", "energetic", "authentic"],
        1,
        "Pessimistic means expecting the worst outcome.",
    ),
    (
        "Which word is closest in meaning to 'abundant'?",
        ["scarce", "fragile", "hollow", "plentiful"],
        3,
        "Abundant and plentiful both mean existing in large quantities.",
    ),
    (
        "Choose the correct word: 'Please _____ your seatbelt.'",
        ["fasten", "fast", "fastly", "fastened"],
        0,
        "'Fasten' is the verb. 'Fast' is an adjective or adverb.",
    ),
    (
        "What does 'reluctant' mean?",
        ["excited", "confused", "unwilling", "exhausted"],
        2,
        "Reluctant means hesitant or unwilling to do something.",
    ),
    (
        "Which word means 'happening every year'?",
        ["biennial", "annual", "perennial", "monthly"],
        1,
        "Annual means yearly. Biennial means every two years.",
    ),
    (
        "The instructions were _____ — nobody understood them.",
        ["obvious", "concise", "explicit", "ambiguous"],
        3,
        "Ambiguous means open to more than one interpretation.",
    ),
    (
        "Which is the correct past tense of 'lie', meaning to recline?",
        ["lied", "lay", "laid", "lain"],
        1,
        "Lie / lay / lain. 'Lied' is the past of 'lie' meaning to tell an untruth.",
    ),
    (
        "'Meticulous' most nearly means:",
        ["very fast", "very loud", "very careful", "very rare"],
        2,
        "Meticulous means showing great attention to detail.",
    ),
    (
        "Choose the correct preposition: 'He is good _____ mathematics.'",
        ["in", "on", "for", "at"],
        3,
        "We say good AT a skill or subject.",
    ),
]


async def seed() -> None:
    init_engine()
    try:
        async with session_scope() as db:
            quiz = (await db.scalars(select(Quiz).where(Quiz.title == DEMO_TITLE))).first()

            if quiz is None:
                quiz = Quiz(
                    title=DEMO_TITLE,
                    description="Ten quick vocabulary questions. Answer fast for bonus points.",
                    base_points=100,
                    speed_bonus_max=50,
                )
                db.add(quiz)
                await db.flush()
                for position, (prompt, choices, correct, explanation) in enumerate(QUESTIONS):
                    db.add(
                        Question(
                            quiz_id=quiz.id,
                            position=position,
                            prompt=prompt,
                            choices=choices,
                            correct_index=correct,
                            time_limit_seconds=20,
                            explanation=explanation,
                        )
                    )
                print(f"created quiz  {quiz.id}  {len(QUESTIONS)} questions")
            else:
                print(f"quiz exists   {quiz.id}")

            # A live session on the fixed demo code. The partial unique index allows only one,
            # so re-seeding reuses the existing session instead of colliding.
            existing = (
                await db.scalars(
                    select(QuizSession).where(
                        QuizSession.join_code == DEMO_CODE,
                        QuizSession.status != SessionStatus.ENDED,
                    )
                )
            ).first()

            if existing is None:
                host_token = mint_host_token()
                quiz_session = QuizSession(
                    quiz_id=quiz.id,
                    join_code=DEMO_CODE,
                    status=SessionStatus.LOBBY,
                    host_token_hash=hash_host_token(host_token),
                    max_participants=500,
                )
                db.add(quiz_session)
                await db.flush()
                print(f"created session {quiz_session.id}  code={DEMO_CODE}")
                print()
                print("  HOST TOKEN (shown once — paste it into the host console):")
                print(f"  {host_token}")
            else:
                print(f"session exists  {existing.id}  code={DEMO_CODE}  status={existing.status}")
                print()
                print("  The host token was printed when this session was first created.")
                print("  To get a fresh one, end this session or run:  make seed-reset")

            await db.commit()

        print()
        print(f"  Join at http://localhost:5173 with code  {DEMO_CODE}")
    finally:
        await dispose_engine()


if __name__ == "__main__":
    get_settings()
    try:
        asyncio.run(seed())
    except KeyboardInterrupt:
        sys.exit(130)
