"""Server frame builders. Mirrors docs/04 §4.

Frames are built as plain dicts rather than pydantic models: this is the hottest loop in the
process (one frame per socket per tick), and skipping a model construction plus `.model_dump()`
on every one of them is measurable at fan-out scale. The shapes are pinned by the contract doc
and asserted in the realtime tests.
"""

from __future__ import annotations

import datetime as dt
import uuid
from typing import Any

from app.db.base import utcnow
from app.models import Question
from app.schemas.quiz import (
    AnswerSnapshot,
    LeaderboardFrame,
    ParticipantPublic,
    QuestionAdminView,
    QuestionPublic,
    SessionPublic,
)


def _iso(value: dt.datetime | None) -> str | None:
    if value is None:
        return None
    return value.astimezone(dt.UTC).isoformat().replace("+00:00", "Z")


def question_public(question: Question) -> QuestionPublic:
    """Strip a question down to what a participant may see.

    `correct_index` is not a field on `QuestionPublic`, so it cannot travel — the guarantee is
    structural rather than a remembered `del` (docs/04 §4.3).
    """
    return QuestionPublic(
        id=question.id,
        index=question.position,
        prompt=question.prompt,
        choices=list(question.choices),
        time_limit_seconds=question.time_limit_seconds,
    )


def joined(
    *,
    participant: ParticipantPublic,
    session: SessionPublic,
    question: QuestionPublic | None,
    already_answered: bool,
    leaderboard: LeaderboardFrame,
    current_answer: AnswerSnapshot | None = None,
) -> dict[str, Any]:
    """The full snapshot.

    Also the resume payload (F6 AC-2): reconnecting produces exactly this, so first-connect and
    resume are one code path — and every test that connects therefore exercises resume too.

    `current_answer` carries the stored answer for the open question, so a page reload restores
    the learner's selection and feedback instead of showing locked choices with no explanation.
    """
    return {
        "type": "joined",
        "participant": participant.model_dump(mode="json"),
        "session": session.model_dump(mode="json"),
        "question": question.model_dump(mode="json") if question else None,
        "already_answered": already_answered,
        "current_answer": current_answer.model_dump(mode="json") if current_answer else None,
        "leaderboard": leaderboard.model_dump(mode="json"),
    }


def host_joined(
    *,
    session: SessionPublic,
    question: QuestionAdminView | None,
    started_at: dt.datetime | None,
    deadline_at: dt.datetime | None,
    leaderboard: LeaderboardFrame,
) -> dict[str, Any]:
    """The host's snapshot: the same session state, plus the answer key.

    A host is watching, not playing — there is no participant, no score, and no way to answer
    (docs/11 §2).
    """
    return {
        "type": "host_joined",
        "session": session.model_dump(mode="json"),
        "question": question.model_dump(mode="json") if question else None,
        "started_at": _iso(started_at),
        "deadline_at": _iso(deadline_at),
        "server_time": _iso(utcnow()),
        "leaderboard": leaderboard.model_dump(mode="json"),
    }


def question_started_host(
    question: QuestionAdminView, started_at: dt.datetime, deadline_at: dt.datetime
) -> dict[str, Any]:
    """The host variant of `question_started`, carrying the answer key.

    Delivered only to connections flagged `is_host` (`Hub.broadcast(host_frame=...)`), so the
    player frame is untouched by construction.
    """
    return {
        "type": "question_started",
        "question": question.model_dump(mode="json"),
        "started_at": _iso(started_at),
        "deadline_at": _iso(deadline_at),
        "server_time": _iso(utcnow()),
    }


def question_admin_view(question: Question) -> QuestionAdminView:
    return QuestionAdminView(
        id=question.id,
        index=question.position,
        prompt=question.prompt,
        choices=list(question.choices),
        time_limit_seconds=question.time_limit_seconds,
        correct_index=question.correct_index,
        explanation=question.explanation,
    )


def participant_joined(
    participant_id: uuid.UUID, display_name: str, participant_count: int
) -> dict[str, Any]:
    return {
        "type": "participant_joined",
        "participant_id": str(participant_id),
        "display_name": display_name,
        "participant_count": participant_count,
    }


def participant_left(
    participant_id: uuid.UUID, display_name: str, participant_count: int
) -> dict[str, Any]:
    return {
        "type": "participant_left",
        "participant_id": str(participant_id),
        "display_name": display_name,
        "participant_count": participant_count,
    }


def question_started(
    question: QuestionPublic, started_at: dt.datetime, deadline_at: dt.datetime
) -> dict[str, Any]:
    return {
        "type": "question_started",
        "question": question.model_dump(mode="json"),
        "started_at": _iso(started_at),
        "deadline_at": _iso(deadline_at),
        # Lets the client correct for clock skew. The countdown is cosmetic either way — the
        # server decides lateness (ADR-002).
        "server_time": _iso(utcnow()),
    }


def question_ended(
    *,
    question_id: uuid.UUID,
    correct_index: int,
    explanation: str | None,
    distribution: list[int],
    leaderboard: LeaderboardFrame,
) -> dict[str, Any]:
    return {
        "type": "question_ended",
        "question_id": str(question_id),
        "correct_index": correct_index,
        "explanation": explanation,
        "distribution": distribution,
        "leaderboard": leaderboard.model_dump(mode="json"),
    }


def answer_result(
    *,
    question_id: uuid.UUID,
    choice_index: int,
    correct: bool,
    correct_index: int,
    points_awarded: int,
    total_score: int,
    elapsed_ms: int,
    is_late: bool,
    duplicate: bool,
    client_msg_id: str | None,
) -> dict[str, Any]:
    return {
        "type": "answer_result",
        "question_id": str(question_id),
        "choice_index": choice_index,
        "correct": correct,
        # Revealed to this participant only — they have committed, so it cannot help them.
        "correct_index": correct_index,
        "points_awarded": points_awarded,
        "total_score": total_score,
        "elapsed_ms": elapsed_ms,
        "is_late": is_late,
        "duplicate": duplicate,
        "client_msg_id": client_msg_id,
    }


def leaderboard(frame: LeaderboardFrame) -> dict[str, Any]:
    return {"type": "leaderboard", **frame.model_dump(mode="json")}


def session_ended(final: LeaderboardFrame) -> dict[str, Any]:
    return {"type": "session_ended", "final_leaderboard": final.model_dump(mode="json")}


def ping() -> dict[str, Any]:
    return {"type": "ping", "server_time": _iso(utcnow())}


def error(code: str, message: str) -> dict[str, Any]:
    return {"type": "error", "code": code, "message": message}
