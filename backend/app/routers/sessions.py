"""Session REST endpoints (docs/04 §1).

Thin by design: parse, call one service method, shape the response. No rules here.
"""

from __future__ import annotations

import uuid

from fastapi import APIRouter, status

from app.core import errors
from app.core.deps import HostTokenDep, SessionDep, SessionServiceDep, SettingsDep, StoreDep
from app.core.security import normalise_join_code
from app.repositories.quiz_repo import QuizRepo
from app.repositories.session_repo import SessionRepo
from app.schemas.quiz import (
    CreateSessionRequest,
    CreateSessionResponse,
    JoinRequest,
    JoinResponse,
    LeaderboardFrame,
    QuestionStats,
    QuizSummary,
    SessionPublic,
)
from app.services.leaderboard_service import LeaderboardService

router = APIRouter(tags=["sessions"])


@router.get("/quizzes", response_model=list[QuizSummary])
async def list_quizzes(session: SessionDep) -> list[QuizSummary]:
    return [
        QuizSummary(
            id=quiz.id,
            title=quiz.title,
            description=quiz.description,
            question_count=count,
        )
        for quiz, count in await QuizRepo(session).list_quizzes()
    ]


@router.post("/sessions", response_model=CreateSessionResponse, status_code=status.HTTP_201_CREATED)
async def create_session(
    body: CreateSessionRequest, service: SessionServiceDep
) -> CreateSessionResponse:
    """Create a live session. The host token in the response is shown once and never again."""
    quiz_session, host_token = await service.create_session(body.quiz_id, body.max_participants)
    return CreateSessionResponse(
        session=await service.session_public(quiz_session), host_token=host_token
    )


@router.post("/sessions/join", response_model=JoinResponse)
async def join_session(body: JoinRequest, service: SessionServiceDep) -> JoinResponse:
    """Join by code (F1).

    Joining over REST rather than inside the socket is deliberate: the four failure modes
    (unknown code, ended session, duplicate name, session full) are ordinary HTTP errors here,
    where a socket could only close with an opaque code (ADR-001).
    """
    return await service.join(body.join_code, body.display_name)


@router.get("/sessions/{join_code}", response_model=SessionPublic)
async def get_session(
    join_code: str, service: SessionServiceDep, session: SessionDep
) -> SessionPublic:
    quiz_session = await SessionRepo(session).get_by_code(normalise_join_code(join_code))
    if quiz_session is None:
        raise errors.session_not_found()
    return await service.session_public(quiz_session)


# ── Host controls (F3). Each requires `Authorization: Bearer <host_token>`. ──────────────────


@router.post("/sessions/{session_id}/start", response_model=SessionPublic)
async def start_session(
    session_id: uuid.UUID, service: SessionServiceDep, token: HostTokenDep
) -> SessionPublic:
    return await service.session_public(await service.start(session_id, token))


@router.post("/sessions/{session_id}/next", response_model=SessionPublic)
async def next_question(
    session_id: uuid.UUID, service: SessionServiceDep, token: HostTokenDep
) -> SessionPublic:
    return await service.session_public(await service.next_question(session_id, token))


@router.post("/sessions/{session_id}/end", response_model=SessionPublic)
async def end_session(
    session_id: uuid.UUID, service: SessionServiceDep, token: HostTokenDep
) -> SessionPublic:
    return await service.session_public(await service.end(session_id, token))


@router.get("/sessions/{session_id}/leaderboard", response_model=LeaderboardFrame)
async def get_leaderboard(
    session_id: uuid.UUID,
    session: SessionDep,
    settings: SettingsDep,
    store: StoreDep,
    limit: int = 20,
) -> LeaderboardFrame:
    """Non-realtime read — for a late-loading page, or a client whose socket is down."""
    quiz_session = await SessionRepo(session).get(session_id)
    if quiz_session is None:
        raise errors.session_not_found()
    service = LeaderboardService(session, store, settings)
    return await service.frame_for(quiz_session, None, limit=min(limit, 1000))


@router.get("/sessions/{session_id}/stats", response_model=QuestionStats)
async def question_stats(
    session_id: uuid.UUID, service: SessionServiceDep, token: HostTokenDep, session: SessionDep
) -> QuestionStats:
    """Answer distribution for the current question — host console only."""
    quiz_session = await service.authorise_host(session_id, token)
    question = await QuizRepo(session).question_at(
        quiz_session.quiz_id, quiz_session.current_question_index
    )
    if question is None:
        raise errors.invalid_state("No question is open.")
    return QuestionStats(
        question_id=question.id,
        prompt=question.prompt,
        correct_index=question.correct_index,
        distribution=await service.answers.distribution(
            session_id, question.id, len(question.choices)
        ),
        answered_count=await service.answers.answered_count(session_id, question.id),
    )
