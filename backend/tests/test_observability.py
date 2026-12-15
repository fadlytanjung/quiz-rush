"""F8 — metrics, request IDs, health."""

from __future__ import annotations


def test_metrics_endpoint(client, seeded) -> None:
    """AC-1: the Prometheus surface exposes the series docs/06 §2 promises."""
    response = client.get("/api/v1/metrics")
    assert response.status_code == 200
    body = response.text

    for metric in (
        "quiz_http_requests_total",
        "quiz_http_request_duration_seconds",
        "quiz_connections_open",
        "quiz_frames_dropped_total",
        "quiz_broadcast_lag_seconds",
        "quiz_answers_total",
        "quiz_scoring_duration_seconds",
        "quiz_leaderboard_reads_total",
        "quiz_bus_events_total",
    ):
        assert metric in body, f"{metric} missing from /metrics"


def test_request_id_propagates(client, seeded) -> None:
    """AC-2: a client-supplied request id is honoured and echoed.

    Honouring an inbound id is what lets a caller correlate their logs with ours — the reason a
    report of "it broke at 14:32" becomes one query instead of a search.
    """
    supplied = "test-request-id-12345"
    response = client.get("/api/v1/quizzes", headers={"X-Request-ID": supplied})
    assert response.headers["X-Request-ID"] == supplied

    # Without one, we mint it — the header is always present.
    generated = client.get("/api/v1/quizzes")
    assert generated.headers.get("X-Request-ID")

    # And an error body carries the same id as the header, so a screenshot is actionable.
    failed = client.post(
        "/api/v1/sessions/join",
        json={"join_code": "ZZZZZZ", "display_name": "x"},
        headers={"X-Request-ID": supplied},
    )
    assert failed.json()["error"]["request_id"] == supplied


def test_health_endpoints(client, seeded) -> None:
    """AC-3: liveness never touches a dependency; readiness reports each one separately."""
    live = client.get("/api/v1/health")
    assert live.status_code == 200
    assert live.json()["status"] == "ok"

    ready = client.get("/api/v1/health/ready")
    assert ready.status_code == 200
    body = ready.json()
    assert body["postgres"] is True
    # Redis down is `degraded`, not unready — evicting every instance because a cache is down
    # would turn a partial outage into a total one (docs/05 §5.4).
    assert body["status"] in {"ok", "degraded"}
    assert isinstance(body["redis"], bool)


def test_scoring_latency_histogram(client, seeded) -> None:
    """AC-4: scoring latency is a histogram, not an average.

    An average hides the tail, and the tail is the participant who thinks the quiz is broken.
    """
    alex = client.post(
        "/api/v1/sessions/join",
        json={"join_code": seeded["join_code"], "display_name": "Alex"},
    ).json()
    client.post(f"/api/v1/sessions/{seeded['session_id']}/start", headers=seeded["host_headers"])

    with client.websocket_connect("/api/v1/sessions/stream") as ws:
        ws.send_json({"type": "join", "participant_token": alex["participant_token"]})
        # Connecting after the question opened, so `question_started` was already broadcast and
        # missed. The snapshot carries the open question — which is exactly the resume path
        # (F6 AC-2) doing its job.
        snapshot = ws.receive_json()
        assert snapshot["question"] is not None
        ws.send_json(
            {
                "type": "answer",
                "question_id": snapshot["question"]["id"],
                "choice_index": 0,
            }
        )
        for _ in range(10):
            if ws.receive_json().get("type") == "answer_result":
                break

    body = client.get("/api/v1/metrics").text
    assert "quiz_scoring_duration_seconds_bucket" in body
    assert "quiz_scoring_duration_seconds_count" in body
    assert 'quiz_answers_total{outcome="scored"}' in body


def test_metrics_route_label_is_the_template(client, seeded) -> None:
    """Cardinality guard: the label must be the route template, never the raw path.

    Labelling by raw path mints one Prometheus time series per join code and per session id —
    unbounded cardinality that looks fine in development and kills the metrics store in
    production. The label is the router's own path, so it carries no `/api/v1` prefix.
    """
    client.get(f"/api/v1/sessions/{seeded['join_code']}")
    body = client.get("/api/v1/metrics").text

    assert 'route="/sessions/{join_code}"' in body
    assert seeded["join_code"] not in body


def test_unmatched_paths_share_one_series(client, seeded) -> None:
    """A 404 has no route, so random URLs must not each create their own series."""
    for path in ("/api/v1/nope-one", "/api/v1/nope-two", "/api/v1/nope-three"):
        client.get(path)
    body = client.get("/api/v1/metrics").text

    assert 'route="unmatched"' in body
    assert "nope-one" not in body
