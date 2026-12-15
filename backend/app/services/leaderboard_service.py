"""Leaderboard rendering, with a Postgres fallback.

Owns the two things the store does not: rebuilding a lost ZSET from durable state, and degrading
to Postgres when Redis is unreachable (F5 AC-6, AC-7).
"""

from __future__ import annotations

import logging
import uuid

from sqlalchemy.ext.asyncio import AsyncSession

from app.core import metrics
from app.core.config import Settings
from app.models import QuizSession
from app.realtime.hub import LeaderboardRender
from app.repositories.leaderboard_repo import LeaderboardStore, StandingEntry
from app.repositories.participant_repo import ParticipantRepo
from app.schemas.quiz import LeaderboardEntry, LeaderboardFrame
from app.services.scoring import tiebreak_deciseconds

log = logging.getLogger(__name__)


class LeaderboardService:
    def __init__(self, session: AsyncSession, store: LeaderboardStore, settings: Settings) -> None:
        self.s = session
        self.store = store
        self.settings = settings
        self.participants = ParticipantRepo(session)

    # ── writes ──────────────────────────────────────────────────────────────────────────────

    async def sync_participant(self, quiz_session: QuizSession, participant) -> None:
        """Mirror a participant's committed totals into the store.

        Called after the answer transaction commits, with the values Postgres just accepted —
        never a locally-computed delta (docs/05 §3.1). Failure is swallowed: Redis is derived
        state, and a leaderboard that is briefly stale beats an answer that fails to score.
        """
        anchor = quiz_session.created_at.timestamp() * 1000
        # Never scored -> tie-break on when they JOINED, so the lobby lists people in arrival
        # order. Falling back to the session anchor gave every unscored player an identical
        # composite, and Redis then ordered them arbitrarily by member id.
        scored_at = _tiebreak_at(participant, anchor)
        try:
            await self.store.upsert(
                quiz_session.id,
                participant.id,
                display_name=participant.display_name,
                score=participant.score,
                correct_count=participant.correct_count,
                tiebreak_ds=tiebreak_deciseconds(anchor, scored_at),
            )
        except Exception:  # noqa: BLE001
            log.warning("leaderboard sync failed; will self-heal on rebuild", exc_info=True)

    async def rebuild(self, quiz_session: QuizSession) -> list[StandingEntry]:
        """Reload a session's standings from Postgres — the recovery path.

        Runs lazily: a read that finds an empty store for a session that has participants
        rebuilds it. A cold instance therefore needs no warm-up handshake, and a Redis flush
        costs one query rather than a session (docs/05 §3.3).
        """
        participants = await self.participants.list_for_session(quiz_session.id)
        anchor = quiz_session.created_at.timestamp() * 1000
        entries = [
            (
                StandingEntry(p.id, p.display_name, p.score, p.correct_count),
                tiebreak_deciseconds(anchor, _tiebreak_at(p, anchor)),
            )
            for p in participants
        ]
        try:
            await self.store.load(quiz_session.id, entries)
        except Exception:  # noqa: BLE001
            log.warning("leaderboard rebuild failed", exc_info=True)
        return [entry for entry, _ in entries]

    # ── reads ───────────────────────────────────────────────────────────────────────────────

    async def render(
        self, quiz_session: QuizSession, needing_ranks: list[uuid.UUID]
    ) -> LeaderboardRender:
        """Render one session's standings for a broadcast tick.

        `needing_ranks` are the participants connected to this instance; those outside the top N
        get their own row attached. Ranks are fetched with one pipelined call rather than one
        per socket (docs/05 §4.3).
        """
        limit = self.settings.leaderboard_top_n
        entries, participant_count, from_redis = await self._standings(quiz_session, limit)

        metrics.leaderboard_reads.labels("redis" if from_redis else "postgres").inc()

        top_ids = {entry.participant_id for entry in entries}
        own: dict[uuid.UUID, LeaderboardEntry] = {}
        outside = [pid for pid in needing_ranks if pid not in top_ids]
        if outside:
            own = await self._ranks_for(quiz_session, outside, from_redis)

        try:
            version = await self.store.next_version(quiz_session.id)
        except Exception:  # noqa: BLE001
            version = 0

        return LeaderboardRender(
            version=version,
            participant_count=participant_count,
            entries=entries,
            own=own,
        )

    async def frame_for(
        self,
        quiz_session: QuizSession,
        participant_id: uuid.UUID | None,
        *,
        limit: int | None = None,
    ) -> LeaderboardFrame:
        """A one-off snapshot — for a REST read, or the `joined` payload."""
        limit = limit or self.settings.leaderboard_top_n
        entries, participant_count, from_redis = await self._standings(quiz_session, limit)
        metrics.leaderboard_reads.labels("redis" if from_redis else "postgres").inc()

        own = None
        if participant_id is not None and participant_id not in {e.participant_id for e in entries}:
            ranks = await self._ranks_for(quiz_session, [participant_id], from_redis)
            own = ranks.get(participant_id)

        try:
            version = await self.store.next_version(quiz_session.id)
        except Exception:  # noqa: BLE001
            version = 0

        return LeaderboardFrame(
            version=version,
            participant_count=participant_count,
            entries=entries,
            own=own,
        )

    async def final_frame(self, quiz_session: QuizSession) -> LeaderboardFrame:
        """The end-of-session standings: everyone, not a top-N slice (docs/04 §4.7)."""
        return await self.frame_for(quiz_session, None, limit=10_000)

    # ── internals ───────────────────────────────────────────────────────────────────────────

    async def _standings(
        self, quiz_session: QuizSession, limit: int
    ) -> tuple[list[LeaderboardEntry], int, bool]:
        """Top-N plus the participant total. Returns whether Redis served it."""
        try:
            entries = await self.store.top(quiz_session.id, limit)
            count = await self.store.count(quiz_session.id)
            if not entries and count == 0:
                # Either a genuinely empty session or a lost ZSET. Rebuilding is cheap and
                # settles the question either way.
                rebuilt = await self.rebuild(quiz_session)
                if rebuilt:
                    entries = rebuilt[:limit]
                    count = len(rebuilt)
            return self._to_entries(entries), count, True
        except Exception:  # noqa: BLE001 — Redis is down: serve from durable state (F5 AC-7)
            log.warning("leaderboard store unavailable; falling back to postgres", exc_info=True)
            return await self._standings_from_db(quiz_session, limit)

    async def _standings_from_db(
        self, quiz_session: QuizSession, limit: int
    ) -> tuple[list[LeaderboardEntry], int, bool]:
        participants = await self.participants.list_for_session(quiz_session.id)
        entries = [
            StandingEntry(p.id, p.display_name, p.score, p.correct_count) for p in participants
        ]
        return self._to_entries(entries[:limit]), len(entries), False

    async def _ranks_for(
        self, quiz_session: QuizSession, participant_ids: list[uuid.UUID], from_redis: bool
    ) -> dict[uuid.UUID, LeaderboardEntry]:
        result: dict[uuid.UUID, LeaderboardEntry] = {}
        if from_redis:
            try:
                for pid in participant_ids:
                    found = await self.store.rank_of(quiz_session.id, pid)
                    if found is not None:
                        rank, entry = found
                        result[pid] = _entry(rank, entry)
                return result
            except Exception:  # noqa: BLE001
                log.warning("rank lookup failed; falling back to postgres", exc_info=True)

        wanted = set(participant_ids)
        for index, participant in enumerate(
            await self.participants.list_for_session(quiz_session.id)
        ):
            if participant.id in wanted:
                result[participant.id] = LeaderboardEntry(
                    rank=index + 1,
                    participant_id=participant.id,
                    display_name=participant.display_name,
                    score=participant.score,
                    correct_count=participant.correct_count,
                )
        return result

    @staticmethod
    def _to_entries(entries: list[StandingEntry]) -> list[LeaderboardEntry]:
        return [_entry(index + 1, entry) for index, entry in enumerate(entries)]


def _tiebreak_at(participant, anchor_ms: float) -> float:
    """The moment this participant's current standing was reached, in epoch ms.

    Their last scoring event if they have one; otherwise when they joined. Falling back to the
    session anchor would make every unscored player tie exactly.
    """
    if participant.last_scored_at:
        return participant.last_scored_at.timestamp() * 1000
    if participant.joined_at:
        return participant.joined_at.timestamp() * 1000
    return anchor_ms


def _entry(rank: int, entry: StandingEntry) -> LeaderboardEntry:
    return LeaderboardEntry(
        rank=rank,
        participant_id=entry.participant_id,
        display_name=entry.display_name,
        score=entry.score,
        correct_count=entry.correct_count,
    )
