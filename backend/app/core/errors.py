"""Error taxonomy and the single place errors are rendered.

`AppError` is the only exception the application raises on purpose. It is rendered two ways —
to the REST envelope (docs/04 §5) and to a WebSocket `error` frame — so a rule expressed once in
a service produces the right shape on both transports.

Anything else that escapes becomes `internal_error` with a generic message and a `request_id`.
Internals never reach a client.
"""

from __future__ import annotations

import logging
from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.core.context import get_request_id

log = logging.getLogger(__name__)


class AppError(Exception):
    """A deliberate, client-facing failure.

    `fatal` marks the errors that must tear a WebSocket down (bad credentials) as opposed to the
    ones a socket should survive (a late answer). Closing a socket over a late answer would be a
    worse experience than the late answer itself.
    """

    def __init__(
        self,
        code: str,
        message: str,
        status_code: int = 400,
        *,
        details: Any = None,
        fatal: bool = False,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code
        self.details = details
        self.fatal = fatal

    def as_frame(self) -> dict[str, Any]:
        frame: dict[str, Any] = {"type": "error", "code": self.code, "message": self.message}
        if self.details is not None:
            frame["details"] = self.details
        return frame


# ── The taxonomy (docs/04 §5). Constructors, so a code is never a loose string. ─────────────


def session_not_found(detail: str = "No live session was found for that code.") -> AppError:
    return AppError("session_not_found", detail, 404)


def session_ended() -> AppError:
    return AppError("session_ended", "This quiz session has already finished.", 409)


def session_full(limit: int) -> AppError:
    return AppError("session_full", f"This session is full ({limit} participants).", 409)


def name_taken() -> AppError:
    return AppError("name_taken", "That name is already in use in this session.", 409)


def invalid_state(detail: str) -> AppError:
    return AppError("invalid_state", detail, 409)


def question_not_active() -> AppError:
    return AppError("question_not_active", "That question is not currently open.", 409)


def forbidden(detail: str = "Host credentials are missing or invalid.") -> AppError:
    return AppError("forbidden", detail, 403)


def unauthenticated(detail: str = "Invalid or expired token.") -> AppError:
    # fatal: a socket presenting bad credentials has nothing valid left to do.
    return AppError("unauthenticated", detail, 401, fatal=True)


def validation_error(detail: str, details: Any = None) -> AppError:
    return AppError("validation_error", detail, 422, details=details)


def rate_limited() -> AppError:
    return AppError("rate_limited", "Too many messages. Slow down.", 429)


# ── Rendering ───────────────────────────────────────────────────────────────────────────────


def _envelope(code: str, message: str, details: Any = None) -> dict[str, Any]:
    return {
        "error": {
            "code": code,
            "message": message,
            "details": details,
            "request_id": get_request_id(),
        }
    }


def install_exception_handlers(app: FastAPI) -> None:
    @app.exception_handler(AppError)
    async def _app_error(_: Request, exc: AppError) -> JSONResponse:
        # 4xx is a client mistake, not our incident — INFO, not ERROR (docs/06 §3).
        log.info("app_error", extra={"code": exc.code, "status": exc.status_code})
        return JSONResponse(
            status_code=exc.status_code,
            content=_envelope(exc.code, exc.message, exc.details),
        )

    @app.exception_handler(RequestValidationError)
    async def _validation(_: Request, exc: RequestValidationError) -> JSONResponse:
        return JSONResponse(
            status_code=422,
            content=_envelope(
                "validation_error",
                "The request body failed validation.",
                # str() the raw errors: pydantic puts non-JSON-serialisable objects in `ctx`.
                [{"loc": e.get("loc"), "msg": e.get("msg")} for e in exc.errors()],
            ),
        )

    @app.exception_handler(StarletteHTTPException)
    async def _http(_: Request, exc: StarletteHTTPException) -> JSONResponse:
        codes = {401: "unauthenticated", 403: "forbidden", 404: "not_found", 429: "rate_limited"}
        return JSONResponse(
            status_code=exc.status_code,
            content=_envelope(codes.get(exc.status_code, "http_error"), str(exc.detail)),
        )

    @app.exception_handler(Exception)
    async def _unhandled(_: Request, exc: Exception) -> JSONResponse:
        log.exception("unhandled_exception", exc_info=exc)
        return JSONResponse(
            status_code=500,
            content=_envelope(
                "internal_error",
                "Something went wrong on our side. Quote the request_id if you report this.",
            ),
        )
