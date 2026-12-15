"""HTTP middleware: request IDs and RED metrics."""

from __future__ import annotations

import logging
import time
import uuid

from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint
from starlette.requests import Request
from starlette.responses import Response

from app.core import metrics
from app.core.context import set_request_id

log = logging.getLogger("app.access")


class RequestIdMiddleware(BaseHTTPMiddleware):
    """Accept the client's `X-Request-ID` or mint one, and echo it back.

    Honouring an inbound id lets a caller correlate their logs with ours — the reason a user
    report of "it broke at 14:32" becomes one query instead of a search (docs/06 §3).
    """

    async def dispatch(self, request: Request, call_next: RequestResponseEndpoint) -> Response:
        request_id = request.headers.get("X-Request-ID") or str(uuid.uuid4())
        set_request_id(request_id)
        response = await call_next(request)
        response.headers["X-Request-ID"] = request_id
        return response


class MetricsMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next: RequestResponseEndpoint) -> Response:
        started = time.perf_counter()
        try:
            response = await call_next(request)
            status = response.status_code
            return response
        except Exception:
            status = 500
            raise
        finally:
            elapsed = time.perf_counter() - started
            # Resolved AFTER the request, not before: `scope["route"]` is set by the router when
            # it matches, so reading it up front always misses and silently falls back to the raw
            # path — which would mint a Prometheus time series per session id and per join code.
            # That is an unbounded-cardinality bug that looks fine until the metrics store dies.
            route = _route_template(request)
            metrics.http_requests.labels(request.method, route, str(status)).inc()
            metrics.http_duration.labels(request.method, route).observe(elapsed)
            if not route.endswith("/metrics"):
                log.info(
                    "request",
                    extra={
                        "method": request.method,
                        "route": route,
                        "status": status,
                        "duration_ms": round(elapsed * 1000, 2),
                    },
                )


def _route_template(request: Request) -> str:
    """The route template ("/sessions/{session_id}/next"), never the raw path.

    An unmatched path (a 404) has no route, and returning its raw path would let an attacker
    create unlimited series by requesting random URLs. Those collapse to one bucket instead.
    """
    route = request.scope.get("route")
    path = getattr(route, "path", None)
    return path or "unmatched"
