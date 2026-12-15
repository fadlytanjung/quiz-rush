"""WebSocket frame types. Mirrors docs/04 §3 and §4.

Client frames are validated by pydantic at the boundary, so a handler never sees a malformed
frame. Server frames are built as plain dicts by `realtime/protocol.py` — they are serialised
on the hottest loop in the process, and skipping a model round-trip there is measurable.
"""

from __future__ import annotations

import uuid
from typing import Literal

from pydantic import BaseModel, Field


class JoinFrame(BaseModel):
    """The required first frame.

    Auth rides here rather than in the URL: query strings are written to access logs and proxy
    logs, and a token in a log is a leaked token. The browser cannot set headers on a WebSocket
    handshake, so the first frame is the only correct place (docs/04 §2).
    """

    type: Literal["join"]
    participant_token: str


class AnswerFrame(BaseModel):
    type: Literal["answer"]
    question_id: uuid.UUID
    choice_index: int = Field(ge=0, le=5)
    # Echoed back untouched so a client can correlate a response with a retried submission.
    client_msg_id: str | None = Field(default=None, max_length=64)


class PingFrame(BaseModel):
    type: Literal["ping"]


class ServerFrameType:
    JOINED = "joined"
    PARTICIPANT_JOINED = "participant_joined"
    PARTICIPANT_LEFT = "participant_left"
    QUESTION_STARTED = "question_started"
    QUESTION_ENDED = "question_ended"
    ANSWER_RESULT = "answer_result"
    LEADERBOARD = "leaderboard"
    SESSION_ENDED = "session_ended"
    PING = "ping"
    ERROR = "error"


class BusEventType:
    """Events that cross instance boundaries via the bus (docs/05 §2)."""

    PARTICIPANT_JOINED = "participant_joined"
    PARTICIPANT_LEFT = "participant_left"
    QUESTION_STARTED = "question_started"
    QUESTION_ENDED = "question_ended"
    SCORE_CHANGED = "score_changed"
    SESSION_ENDED = "session_ended"
