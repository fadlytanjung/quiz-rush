"""Quiz and question data access."""

from __future__ import annotations

import uuid

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Question, Quiz


class QuizRepo:
    def __init__(self, session: AsyncSession) -> None:
        self.s = session

    async def get(self, quiz_id: uuid.UUID) -> Quiz | None:
        return await self.s.get(Quiz, quiz_id)

    async def list_quizzes(self) -> list[tuple[Quiz, int]]:
        q = (
            select(Quiz, func.count(Question.id))
            .outerjoin(Question, Question.quiz_id == Quiz.id)
            .group_by(Quiz.id)
            .order_by(Quiz.created_at.desc())
        )
        return [(row[0], int(row[1])) for row in (await self.s.execute(q)).all()]

    async def questions_for(self, quiz_id: uuid.UUID) -> list[Question]:
        q = select(Question).where(Question.quiz_id == quiz_id).order_by(Question.position)
        return list((await self.s.scalars(q)).all())

    async def question_at(self, quiz_id: uuid.UUID, position: int) -> Question | None:
        q = select(Question).where(Question.quiz_id == quiz_id, Question.position == position)
        return (await self.s.scalars(q)).first()

    async def count_questions(self, quiz_id: uuid.UUID) -> int:
        q = select(func.count()).select_from(Question).where(Question.quiz_id == quiz_id)
        return int((await self.s.scalar(q)) or 0)

    async def add_quiz(self, quiz: Quiz) -> Quiz:
        self.s.add(quiz)
        await self.s.flush()
        return quiz

    async def find_by_title(self, title: str) -> Quiz | None:
        return (await self.s.scalars(select(Quiz).where(Quiz.title == title))).first()

    # ── authoring (admin) ───────────────────────────────────────────────────────────────────

    async def create_quiz(
        self,
        *,
        title: str,
        description: str | None,
        base_points: int = 100,
        speed_bonus_max: int = 50,
    ) -> Quiz:
        quiz = Quiz(
            title=title,
            description=description,
            base_points=base_points,
            speed_bonus_max=speed_bonus_max,
        )
        self.s.add(quiz)
        await self.s.flush()
        return quiz

    async def add_questions(self, quiz_id: uuid.UUID, questions: list[dict]) -> list[Question]:
        """Append questions, continuing the existing position sequence.

        Positions are computed from what is already stored rather than from the input, so
        appending to a quiz that already has questions cannot collide with
        `uq_questions_quiz_position`.
        """
        start = await self.count_questions(quiz_id)
        created: list[Question] = []
        for offset, data in enumerate(questions):
            question = Question(
                quiz_id=quiz_id,
                position=start + offset,
                prompt=data["prompt"],
                choices=data["choices"],
                correct_index=data["correct_index"],
                time_limit_seconds=data.get("time_limit_seconds", 20),
                explanation=data.get("explanation"),
            )
            self.s.add(question)
            created.append(question)
        await self.s.flush()
        return created

    async def delete_question(self, quiz_id: uuid.UUID, question_id: uuid.UUID) -> bool:
        question = await self.s.get(Question, question_id)
        if question is None or question.quiz_id != quiz_id:
            return False
        await self.s.delete(question)
        await self.s.flush()
        await self._compact_positions(quiz_id)
        return True

    async def _compact_positions(self, quiz_id: uuid.UUID) -> None:
        """Close the gap a deletion leaves.

        `next_question` walks positions by index, so a hole would end the session early — it
        would look for position 3, find nothing, and conclude the quiz was over.
        """
        questions = await self.questions_for(quiz_id)
        for index, question in enumerate(questions):
            if question.position != index:
                question.position = index
        await self.s.flush()

    async def update_question(
        self, quiz_id: uuid.UUID, question_id: uuid.UUID, data: dict
    ) -> Question | None:
        question = await self.s.get(Question, question_id)
        if question is None or question.quiz_id != quiz_id:
            return None
        for key in ("prompt", "choices", "correct_index", "time_limit_seconds", "explanation"):
            if key in data and data[key] is not None:
                setattr(question, key, data[key])
        await self.s.flush()
        return question

    async def delete_quiz(self, quiz_id: uuid.UUID) -> bool:
        quiz = await self.s.get(Quiz, quiz_id)
        if quiz is None:
            return False
        await self.s.delete(quiz)
        await self.s.flush()
        return True
