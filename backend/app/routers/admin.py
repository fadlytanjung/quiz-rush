"""Admin API (docs/10).

Everything here requires an admin token except `/admin/login` and `/admin/capabilities`. The
admin surface is **off unless `ADMIN_PASSWORD` is configured** — an admin API that ships with a
known default is worse than no admin API, so it has to be switched on deliberately.

Two things live here that are deliberately absent from the participant API:
- answer keys (`QuestionAdmin` carries `correct_index`)
- the ability to act on any session without its host token
"""

from __future__ import annotations

import logging
import uuid

from fastapi import APIRouter, status
from sqlalchemy import func, select

from app.core import errors
from app.core.config import get_settings
from app.core.deps import AdminDep, SessionDep, SessionServiceDep, SettingsDep
from app.core.security import mint_admin_token, verify_admin_password
from app.models import Participant, Question, Quiz, QuizSession, SessionStatus
from app.repositories.quiz_repo import QuizRepo
from app.repositories.session_repo import SessionRepo
from app.schemas.admin import (
    AddBotsRequest,
    AddBotsResponse,
    AddQuestionsRequest,
    AdminCapabilities,
    AdminLoginRequest,
    AdminLoginResponse,
    CreateQuizRequest,
    QuestionAdmin,
    QuizAdmin,
    SessionAdmin,
)
from app.schemas.generation import GenerateQuizRequest, GenerateQuizResponse
from app.schemas.quiz import CreateSessionResponse, SessionPublic
from app.services.simulation import get_simulation

log = logging.getLogger(__name__)

router = APIRouter(prefix="/admin", tags=["admin"])


# ── auth ────────────────────────────────────────────────────────────────────────────────────


@router.get("/capabilities", response_model=AdminCapabilities)
async def capabilities(settings: SettingsDep) -> AdminCapabilities:
    """Unauthenticated on purpose: the login screen needs to know whether admin exists at all,
    and this leaks nothing beyond which optional features are configured."""
    return AdminCapabilities(
        admin_enabled=settings.admin_enabled,
        generation_enabled=settings.generation_enabled,
        simulation_max_bots=settings.simulation_max_bots,
        model=settings.gemini_model if settings.generation_enabled else None,
    )


@router.post("/login", response_model=AdminLoginResponse)
async def login(body: AdminLoginRequest, settings: SettingsDep) -> AdminLoginResponse:
    if not settings.admin_enabled:
        raise errors.forbidden("The admin API is disabled. Set ADMIN_PASSWORD to enable it.")
    if not verify_admin_password(body.password, settings):
        # Deliberately identical to any other failure: no "wrong password" vs "no such user"
        # distinction to probe, and the comparison itself is constant-time.
        raise errors.forbidden("Incorrect password.")
    return AdminLoginResponse(
        admin_token=mint_admin_token(settings),
        expires_in_seconds=settings.admin_token_ttl_seconds,
    )


# ── quizzes ─────────────────────────────────────────────────────────────────────────────────


@router.get("/quizzes", response_model=list[QuizAdmin])
async def list_quizzes(_: AdminDep, session: SessionDep) -> list[QuizAdmin]:
    rows = (
        await session.execute(
            select(Quiz, func.count(Question.id))
            .outerjoin(Question, Question.quiz_id == Quiz.id)
            .group_by(Quiz.id)
            .order_by(Quiz.created_at.desc())
        )
    ).all()
    return [_quiz_admin(quiz, count) for quiz, count in rows]


@router.get("/quizzes/{quiz_id}", response_model=QuizAdmin)
async def get_quiz(quiz_id: uuid.UUID, _: AdminDep, session: SessionDep) -> QuizAdmin:
    repo = QuizRepo(session)
    quiz = await repo.get(quiz_id)
    if quiz is None:
        raise errors.session_not_found("No quiz with that id.")
    questions = await repo.questions_for(quiz_id)
    return _quiz_admin(quiz, len(questions), questions)


@router.post("/quizzes", response_model=QuizAdmin, status_code=status.HTTP_201_CREATED)
async def create_quiz(body: CreateQuizRequest, _: AdminDep, session: SessionDep) -> QuizAdmin:
    quiz = await QuizRepo(session).create_quiz(
        title=body.title,
        description=body.description,
        base_points=body.base_points,
        speed_bonus_max=body.speed_bonus_max,
    )
    await session.commit()
    return _quiz_admin(quiz, 0)


@router.delete("/quizzes/{quiz_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_quiz(quiz_id: uuid.UUID, _: AdminDep, session: SessionDep) -> None:
    if not await QuizRepo(session).delete_quiz(quiz_id):
        raise errors.session_not_found("No quiz with that id.")
    await session.commit()


@router.post("/quizzes/{quiz_id}/questions", response_model=QuizAdmin)
async def add_questions(
    quiz_id: uuid.UUID, body: AddQuestionsRequest, _: AdminDep, session: SessionDep
) -> QuizAdmin:
    repo = QuizRepo(session)
    if await repo.get(quiz_id) is None:
        raise errors.session_not_found("No quiz with that id.")

    for question in body.questions:
        # Fail with a readable message rather than letting the CHECK constraint raise an
        # IntegrityError the admin cannot act on.
        if question.correct_index >= len(question.choices):
            raise errors.validation_error(
                f"correct_index {question.correct_index} is out of range for "
                f"{len(question.choices)} choices."
            )

    await repo.add_questions(quiz_id, [q.model_dump() for q in body.questions])
    await session.commit()

    quiz = await repo.get(quiz_id)
    questions = await repo.questions_for(quiz_id)
    return _quiz_admin(quiz, len(questions), questions)


@router.delete("/quizzes/{quiz_id}/questions/{question_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_question(
    quiz_id: uuid.UUID, question_id: uuid.UUID, _: AdminDep, session: SessionDep
) -> None:
    if not await QuizRepo(session).delete_question(quiz_id, question_id):
        raise errors.session_not_found("No such question in that quiz.")
    await session.commit()


# ── AI generation ───────────────────────────────────────────────────────────────────────────


@router.post("/quizzes/generate", response_model=GenerateQuizResponse)
async def generate_quiz(
    body: GenerateQuizRequest, _: AdminDep, session: SessionDep, settings: SettingsDep
) -> GenerateQuizResponse:
    """Generate a quiz with the LangGraph pipeline (docs/10 §3).

    The response reports `requested_count` alongside the produced count and every validator
    warning. A generation that silently drops half its questions looks identical to one that
    worked, and an admin needs to be able to tell those apart.
    """
    if not settings.generation_enabled:
        raise AppErrorUnavailable()

    from app.services.quiz_generation import generate

    try:
        title, description, questions, warnings = await generate(body, settings)
    except errors.AppError:
        raise
    except Exception as exc:  # noqa: BLE001 — upstream model failures are not our 500
        log.warning("quiz generation failed", exc_info=True)
        raise errors.AppError(
            "generation_failed",
            "The model could not generate a quiz. Try a narrower topic or fewer questions.",
            502,
        ) from exc

    if not questions:
        raise errors.AppError(
            "generation_failed",
            "Every generated question failed validation. Try rephrasing the topic.",
            502,
            details=[w.model_dump() for w in warnings],
        )

    repo = QuizRepo(session)
    quiz = await repo.create_quiz(title=title or body.topic, description=description)
    await repo.add_questions(quiz.id, questions)
    await session.commit()

    return GenerateQuizResponse(
        quiz_id=str(quiz.id),
        title=quiz.title,
        description=quiz.description,
        question_count=len(questions),
        requested_count=body.question_count,
        warnings=warnings,
        model=settings.gemini_model,
    )


def AppErrorUnavailable() -> errors.AppError:  # noqa: N802 — reads as a constructor at the call site
    return errors.AppError(
        "generation_unavailable",
        "AI generation is not configured on this deployment (GEMINI_API_KEY is unset).",
        503,
    )


# ── sessions ────────────────────────────────────────────────────────────────────────────────


@router.get("/sessions", response_model=list[SessionAdmin])
async def list_sessions(
    _: AdminDep, session: SessionDep, include_ended: bool = False, limit: int = 50
) -> list[SessionAdmin]:
    query = (
        select(
            QuizSession,
            Quiz.title,
            func.count(Question.id.distinct()),
        )
        .join(Quiz, Quiz.id == QuizSession.quiz_id)
        .outerjoin(Question, Question.quiz_id == Quiz.id)
        .group_by(QuizSession.id, Quiz.title)
        .order_by(QuizSession.created_at.desc())
        .limit(min(limit, 200))
    )
    if not include_ended:
        query = query.where(QuizSession.status != SessionStatus.ENDED)

    rows = (await session.execute(query)).all()

    result: list[SessionAdmin] = []
    simulation = get_simulation()
    for quiz_session, title, question_count in rows:
        counts = (
            await session.execute(
                select(
                    func.count(Participant.id),
                    func.count(Participant.id).filter(Participant.is_bot.is_(True)),
                ).where(Participant.session_id == quiz_session.id)
            )
        ).one()
        result.append(
            SessionAdmin(
                id=quiz_session.id,
                quiz_id=quiz_session.quiz_id,
                quiz_title=title,
                join_code=quiz_session.join_code,
                status=quiz_session.status,
                question_count=int(question_count),
                current_question_index=quiz_session.current_question_index,
                participant_count=int(counts[0]),
                # DB count, not the in-process registry: bots added by another instance (or
                # before a restart) are still real participants.
                bot_count=int(counts[1]),
                created_at=quiz_session.created_at,
                started_at=quiz_session.started_at,
                ended_at=quiz_session.ended_at,
            )
        )
        _ = simulation  # registry consulted only for live answer scheduling
    return result


@router.post("/sessions", response_model=CreateSessionResponse, status_code=status.HTTP_201_CREATED)
async def create_session(
    quiz_id: uuid.UUID, _: AdminDep, service: SessionServiceDep
) -> CreateSessionResponse:
    quiz_session, host_token = await service.create_session(quiz_id, None)
    return CreateSessionResponse(
        session=await service.session_public(quiz_session), host_token=host_token
    )


# Admin lifecycle control. These bypass the per-session host token by design: an admin who has
# authenticated should not need a credential that was printed once, hours ago, in another tab.
# The host-token path (routers/sessions.py) still exists for a host who is not an admin.


@router.post("/sessions/{session_id}/start", response_model=SessionPublic)
async def admin_start(
    session_id: uuid.UUID, _: AdminDep, service: SessionServiceDep
) -> SessionPublic:
    return await service.session_public(await service.start(session_id, None, as_admin=True))


@router.post("/sessions/{session_id}/next", response_model=SessionPublic)
async def admin_next(
    session_id: uuid.UUID, _: AdminDep, service: SessionServiceDep
) -> SessionPublic:
    return await service.session_public(
        await service.next_question(session_id, None, as_admin=True)
    )


@router.post("/sessions/{session_id}/end", response_model=SessionPublic)
async def admin_end(
    session_id: uuid.UUID, _: AdminDep, service: SessionServiceDep
) -> SessionPublic:
    return await service.session_public(await service.end(session_id, None, as_admin=True))


# ── simulated participants ──────────────────────────────────────────────────────────────────


@router.post("/sessions/{session_id}/bots", response_model=AddBotsResponse)
async def add_bots(
    session_id: uuid.UUID,
    body: AddBotsRequest,
    _: AdminDep,
    session: SessionDep,
    settings: SettingsDep,
) -> AddBotsResponse:
    """Add simulated participants that join now and answer as questions open (docs/10 §4)."""
    quiz_session = await SessionRepo(session).get(session_id)
    if quiz_session is None:
        raise errors.session_not_found()
    if quiz_session.is_ended:
        raise errors.session_ended()

    simulation = get_simulation()
    existing = simulation.count(session_id)
    allowed = max(0, settings.simulation_max_bots - existing)
    if allowed == 0:
        raise errors.invalid_state(
            f"This session already has the maximum {settings.simulation_max_bots} "
            "simulated players."
        )

    bots = await simulation.add_bots(
        session_id,
        count=min(body.count, allowed),
        accuracy=body.accuracy,
        think_seconds=body.think_seconds,
    )
    return AddBotsResponse(
        added=len(bots),
        total_bots=simulation.count(session_id),
        names=[bot.display_name for bot in bots],
    )


@router.delete("/sessions/{session_id}/bots", status_code=status.HTTP_204_NO_CONTENT)
async def clear_bots(session_id: uuid.UUID, _: AdminDep) -> None:
    """Stop the bots answering.

    Their participant rows and scores stay — deleting them mid-session would rewrite a
    leaderboard people are looking at.
    """
    await get_simulation().clear(session_id)


# ── helpers ─────────────────────────────────────────────────────────────────────────────────


def _quiz_admin(
    quiz: Quiz, question_count: int, questions: list[Question] | None = None
) -> QuizAdmin:
    return QuizAdmin(
        id=quiz.id,
        title=quiz.title,
        description=quiz.description,
        base_points=quiz.base_points,
        speed_bonus_max=quiz.speed_bonus_max,
        question_count=question_count,
        created_at=quiz.created_at,
        questions=[
            QuestionAdmin(
                id=q.id,
                position=q.position,
                prompt=q.prompt,
                choices=list(q.choices),
                correct_index=q.correct_index,
                time_limit_seconds=q.time_limit_seconds,
                explanation=q.explanation,
            )
            for q in (questions or [])
        ],
    )


_ = get_settings  # imported for symmetry with other routers; settings arrive via DI
