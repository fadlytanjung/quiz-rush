"""F5 — the leaderboard: ordering, tie-breaks, own-rank, rebuild, degradation."""

from __future__ import annotations

import os
import uuid

import pytest

from app.core.config import get_settings
from app.db.base import utcnow
from app.models import SessionStatus
from app.repositories.leaderboard_repo import (
    MemoryLeaderboardStore,
    RedisLeaderboardStore,
    decode_points,
    encode_score,
)
from app.services.leaderboard_service import LeaderboardService
from tests.conftest import make_quiz, make_session

# ── The composite encoding (docs/05 §3.2) ───────────────────────────────────────────────────


@pytest.mark.parametrize("points", [0, 1, 99, 150, 1_000, 999_999])
@pytest.mark.parametrize("ds", [0, 1, 500, 86_400 * 10])
def test_composite_roundtrip(points: int, ds: int) -> None:
    """The encoding must be exactly reversible across the whole realistic range.

    If it is not, a participant sees a score the server never awarded — the encoding's one
    unforgivable failure mode, and the reason the cleverness is confined to two functions.
    """
    assert decode_points(encode_score(points, ds)) == points


def test_composite_orders_by_points_then_time() -> None:
    """Higher points always outrank lower, regardless of time; ties go to whoever was first."""
    fast_low = encode_score(100, tiebreak_ds=10)
    slow_high = encode_score(101, tiebreak_ds=99_999)
    assert slow_high > fast_low  # points dominate

    first = encode_score(100, tiebreak_ds=10)
    later = encode_score(100, tiebreak_ds=11)
    assert first > later  # earlier wins the tie


def test_composite_clamps_absurd_time() -> None:
    """A time term beyond the scale must not bleed into the points term."""
    assert decode_points(encode_score(100, tiebreak_ds=10**12)) == 100


# ── Store-level behaviour, run against BOTH implementations (docs/08 §4) ────────────────────


@pytest.fixture(params=["memory", "redis"])
async def store(request):
    """The two implementations must be indistinguishable, or ADR-007 is a lie."""
    if request.param == "memory":
        yield MemoryLeaderboardStore()
        return

    url = os.environ.get("REDIS_URL", "redis://localhost:6380/0")
    try:
        from redis.asyncio import Redis

        client = Redis.from_url(url, decode_responses=True, socket_connect_timeout=1)
        await client.ping()
    except Exception:  # noqa: BLE001
        pytest.skip("no redis available")

    get_settings.cache_clear()
    settings = get_settings()
    redis_store = RedisLeaderboardStore(client, settings)
    yield redis_store
    await client.aclose()


async def test_ordering(store) -> None:
    """AC-1: participants are ordered by score, descending."""
    session_id = uuid.uuid4()
    for name, score in [("Alex", 300), ("Sam", 500), ("Kim", 100)]:
        await store.upsert(
            session_id,
            uuid.uuid4(),
            display_name=name,
            score=score,
            correct_count=1,
            tiebreak_ds=10,
        )
    top = await store.top(session_id, 10)
    assert [e.display_name for e in top] == ["Sam", "Alex", "Kim"]
    assert [e.score for e in top] == [500, 300, 100]
    assert await store.count(session_id) == 3


async def test_tie_break_by_first_to_reach(store) -> None:
    """AC-3: equal scores are ordered by who reached them first."""
    session_id = uuid.uuid4()
    early, late = uuid.uuid4(), uuid.uuid4()
    await store.upsert(
        session_id, late, display_name="Late", score=200, correct_count=2, tiebreak_ds=900
    )
    await store.upsert(
        session_id, early, display_name="Early", score=200, correct_count=2, tiebreak_ds=100
    )
    top = await store.top(session_id, 10)
    assert [e.display_name for e in top] == ["Early", "Late"]


async def test_own_rank_lookup(store) -> None:
    """AC-5's mechanism: a participant outside the top N can still be ranked cheaply."""
    session_id = uuid.uuid4()
    ids = []
    for i in range(30):
        pid = uuid.uuid4()
        ids.append(pid)
        await store.upsert(
            session_id,
            pid,
            display_name=f"P{i:02d}",
            score=(30 - i) * 10,
            correct_count=1,
            tiebreak_ds=i,
        )

    found = await store.rank_of(session_id, ids[24])
    assert found is not None
    rank, entry = found
    assert rank == 25
    assert entry.display_name == "P24"

    assert await store.rank_of(session_id, uuid.uuid4()) is None


async def test_version_monotonic(store) -> None:
    """AC-4: the version strictly increases, so a client can discard a stale frame."""
    session_id = uuid.uuid4()
    versions = [await store.next_version(session_id) for _ in range(5)]
    assert versions == sorted(versions)
    assert len(set(versions)) == 5


async def test_upsert_replaces_rather_than_accumulates(store) -> None:
    """We mirror the committed total; a second write must not add to the first (docs/05 §3.1)."""
    session_id, pid = uuid.uuid4(), uuid.uuid4()
    await store.upsert(
        session_id, pid, display_name="Alex", score=100, correct_count=1, tiebreak_ds=5
    )
    await store.upsert(
        session_id, pid, display_name="Alex", score=250, correct_count=2, tiebreak_ds=9
    )
    top = await store.top(session_id, 10)
    assert len(top) == 1
    assert top[0].score == 250  # not 350
    assert top[0].correct_count == 2


# ── Service-level: rebuild, own-rank, degradation ───────────────────────────────────────────


async def _session_with_scores(db, scores: list[tuple[str, int]]):
    quiz = await make_quiz(db, questions=2)
    quiz_session, _ = await make_session(db, quiz, status=SessionStatus.ACTIVE)
    from app.repositories.participant_repo import ParticipantRepo

    repo = ParticipantRepo(db)
    participants = []
    for offset, (name, score) in enumerate(scores):
        participant = await repo.create(quiz_session.id, name)
        participant.score = score
        participant.correct_count = 1 if score else 0
        participant.last_scored_at = utcnow().replace(microsecond=offset * 1000)
        participants.append(participant)
    await db.commit()
    return quiz_session, participants


async def test_rebuild_matches_db(db, settings) -> None:
    """AC-6: a store rebuilt from Postgres produces the same ordering."""
    quiz_session, _ = await _session_with_scores(db, [("Alex", 300), ("Sam", 500), ("Kim", 100)])
    store = MemoryLeaderboardStore()
    service = LeaderboardService(db, store, settings)

    rebuilt = await service.rebuild(quiz_session)
    assert [e.display_name for e in rebuilt] == ["Sam", "Alex", "Kim"]

    from_store = await store.top(quiz_session.id, 10)
    assert [e.display_name for e in from_store] == ["Sam", "Alex", "Kim"]


async def test_lazy_rebuild_on_empty_store(db, settings) -> None:
    """A cold instance serves correct standings with no warm-up handshake (docs/05 §3.3)."""
    quiz_session, _ = await _session_with_scores(db, [("Alex", 300), ("Sam", 500)])
    service = LeaderboardService(db, MemoryLeaderboardStore(), settings)

    frame = await service.frame_for(quiz_session, None)
    assert [e.display_name for e in frame.entries] == ["Sam", "Alex"]
    assert frame.participant_count == 2


async def test_own_rank_included_outside_top_n(db, settings) -> None:
    """AC-5: a participant outside the top N still receives their own row."""
    scores = [(f"P{i:02d}", (40 - i) * 10) for i in range(40)]
    quiz_session, participants = await _session_with_scores(db, scores)
    store = MemoryLeaderboardStore()
    service = LeaderboardService(db, store, settings)
    await service.rebuild(quiz_session)

    tail = participants[35]  # comfortably outside the top 20
    frame = await service.frame_for(quiz_session, tail.id)

    assert len(frame.entries) == settings.leaderboard_top_n
    assert tail.id not in {e.participant_id for e in frame.entries}
    assert frame.own is not None
    assert frame.own.participant_id == tail.id
    assert frame.own.rank == 36

    # A participant INSIDE the top N gets no `own` — it would be redundant.
    top_frame = await service.frame_for(quiz_session, participants[0].id)
    assert top_frame.own is None


async def test_degrades_to_postgres(db, settings) -> None:
    """AC-7: with the store unavailable, standings still come back correct and ordered.

    Degradation paths only run during an incident. Untested, they are the code most likely to be
    broken at the exact moment it is needed (docs/08 §3).
    """

    class DeadStore:
        """Every operation fails, the way an unreachable Redis does."""

        async def upsert(self, *a, **kw):
            raise ConnectionError("redis is down")

        async def top(self, *a, **kw):
            raise ConnectionError("redis is down")

        async def rank_of(self, *a, **kw):
            raise ConnectionError("redis is down")

        async def count(self, *a, **kw):
            raise ConnectionError("redis is down")

        async def next_version(self, *a, **kw):
            raise ConnectionError("redis is down")

        async def load(self, *a, **kw):
            raise ConnectionError("redis is down")

        async def clear(self, *a, **kw):
            raise ConnectionError("redis is down")

    quiz_session, participants = await _session_with_scores(
        db, [("Alex", 300), ("Sam", 500), ("Kim", 100)]
    )
    service = LeaderboardService(db, DeadStore(), settings)

    frame = await service.frame_for(quiz_session, None)
    assert [e.display_name for e in frame.entries] == ["Sam", "Alex", "Kim"]
    assert [e.rank for e in frame.entries] == [1, 2, 3]
    assert frame.participant_count == 3

    # And a score write that cannot reach Redis must not raise — the answer already committed.
    await service.sync_participant(quiz_session, participants[0])


async def test_final_frame_includes_everyone(db, settings) -> None:
    """The end-of-session frame is the full standings, not a top-N slice (docs/04 §4.7)."""
    scores = [(f"P{i:02d}", i * 5) for i in range(35)]
    quiz_session, _ = await _session_with_scores(db, scores)
    service = LeaderboardService(db, MemoryLeaderboardStore(), settings)
    await service.rebuild(quiz_session)

    final = await service.final_frame(quiz_session)
    assert len(final.entries) == 35
