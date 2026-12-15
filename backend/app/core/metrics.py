"""Prometheus metrics (docs/06 §2).

Designed backwards from the questions we would ask during an incident, not from what is easy to
count. The realtime metrics — broadcast lag, frames dropped, queue depth — are the ones a
conventional HTTP dashboard does not have and this system needs.
"""

from __future__ import annotations

from prometheus_client import CollectorRegistry, Counter, Gauge, Histogram, generate_latest

REGISTRY = CollectorRegistry()

# ── Request path (RED) ──────────────────────────────────────────────────────────────────────

http_requests = Counter(
    "quiz_http_requests_total",
    "HTTP requests by route and status.",
    ["method", "route", "status"],
    registry=REGISTRY,
)
http_duration = Histogram(
    "quiz_http_request_duration_seconds",
    "HTTP request duration.",
    ["method", "route"],
    buckets=(0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0),
    registry=REGISTRY,
)

# ── Realtime path ───────────────────────────────────────────────────────────────────────────

connections_open = Gauge(
    "quiz_connections_open", "Currently open WebSocket connections.", registry=REGISTRY
)
connections_total = Counter(
    "quiz_connections_total",
    "WebSocket connection attempts by outcome.",
    ["outcome"],  # accepted | rejected_auth | rejected_full
    registry=REGISTRY,
)
active_sessions = Gauge(
    "quiz_active_sessions", "Sessions with at least one connected socket.", registry=REGISTRY
)
frames_sent = Counter(
    "quiz_frames_sent_total", "Frames written to sockets.", ["frame_type"], registry=REGISTRY
)
frames_dropped = Counter(
    "quiz_frames_dropped_total",
    "Frames dropped before delivery. Any sustained rate is a backpressure alarm.",
    ["reason"],  # queue_full | closed
    registry=REGISTRY,
)
send_queue_depth = Histogram(
    "quiz_send_queue_depth",
    "Per-connection outbound queue depth, sampled at flush. Rising p99 precedes drops.",
    buckets=(0, 1, 2, 5, 10, 25, 50, 75, 100),
    registry=REGISTRY,
)
broadcast_lag = Histogram(
    "quiz_broadcast_lag_seconds",
    "Session marked dirty -> frame written to socket. The key realtime SLI.",
    buckets=(0.01, 0.025, 0.05, 0.1, 0.15, 0.25, 0.5, 1.0, 2.0),
    registry=REGISTRY,
)
broadcast_fanout = Histogram(
    "quiz_broadcast_fanout_size",
    "Sockets reached per broadcast — shows what coalescing is buying.",
    buckets=(1, 2, 5, 10, 25, 50, 100, 250, 500),
    registry=REGISTRY,
)

# ── Domain: the metrics that catch *wrong*, not just *slow* ─────────────────────────────────

answers_total = Counter(
    "quiz_answers_total",
    "Answer submissions by outcome. A 'duplicate' spike means clients are retrying.",
    ["outcome"],  # scored | duplicate | late | rejected
    registry=REGISTRY,
)
scoring_duration = Histogram(
    "quiz_scoring_duration_seconds",
    "Answer received -> committed.",
    buckets=(0.001, 0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1.0),
    registry=REGISTRY,
)
leaderboard_reads = Counter(
    "quiz_leaderboard_reads_total",
    "Leaderboard reads by source. Any 'postgres' means Redis is degraded.",
    ["source"],  # redis | postgres
    registry=REGISTRY,
)
leaderboard_rebuilds = Counter(
    "quiz_leaderboard_rebuilds_total",
    "Leaderboard ZSETs rebuilt from Postgres.",
    registry=REGISTRY,
)
sessions_started = Counter("quiz_sessions_started_total", "Sessions started.", registry=REGISTRY)
sessions_ended = Counter("quiz_sessions_ended_total", "Sessions ended.", registry=REGISTRY)
participants_joined = Counter(
    "quiz_participants_joined_total", "Participants joined.", registry=REGISTRY
)

# ── Dependencies ────────────────────────────────────────────────────────────────────────────

redis_operations = Counter(
    "quiz_redis_operations_total", "Redis operations.", ["op", "outcome"], registry=REGISTRY
)
redis_duration = Histogram(
    "quiz_redis_operation_duration_seconds",
    "Redis operation duration.",
    ["op"],
    buckets=(0.0005, 0.001, 0.005, 0.01, 0.05, 0.1, 0.5),
    registry=REGISTRY,
)
db_duration = Histogram(
    "quiz_db_operation_duration_seconds",
    "Database operation duration.",
    ["op"],
    buckets=(0.001, 0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1.0),
    registry=REGISTRY,
)
bus_events = Counter(
    "quiz_bus_events_total",
    # In a healthy N-instance cluster received ~= published * N. Drift means an instance lost
    # its subscription — otherwise invisible, since that instance's own traffic looks fine.
    "Bus events by direction. published vs received is the multi-instance health check.",
    ["event_type", "direction"],
    registry=REGISTRY,
)


def render() -> bytes:
    return generate_latest(REGISTRY)
