"""SQLAlchemy models.

Importing this package registers every table on `Base.metadata`, which is what Alembic's
autogenerate and the test-database bootstrap both read.
"""

from app.models.answer import Answer
from app.models.enums import AnswerOutcome, SessionStatus
from app.models.participant import Participant
from app.models.question import Question
from app.models.quiz import Quiz
from app.models.session import QuizSession

__all__ = [
    "Answer",
    "AnswerOutcome",
    "Participant",
    "Question",
    "Quiz",
    "QuizSession",
    "SessionStatus",
]
