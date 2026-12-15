"""The leaderboard store: a Redis sorted set, with an in-process equivalent.

This is the performance centre of the system (docs/05 §3). Two things are worth reading
carefully: the composite score encoding (§1 below) and the decision to *mirror* rather than
*increment* (§2).
"""

from __future__ import annotations

import logging
import math
import uuid
from dataclasses import dataclass
from typing import Any, Protocol

import orjson

from app.core import metrics
from app.core.config import Settings

log = logging.getLogger(__name__)

# ── §1. The composite score ─────────────────────────────────────────────────────────────────
#
# Two participants on 450 points need a stable, fair order. The rule (F5 AC-3): whoever reached
# the score FIRST ranks higher. We encode that into the sort key itself, so ordering is a
# property of the data structure rather than a post-processing step on the read path:
#
#     composite = points * SCALE  +  (SCALE - 1 - deciseconds_since_session_start)
#
# The integer part orders by points; the remainder orders ascending by time within a points
# tier, because it is subtracted from a constant.
#
# Precision: IEEE-754 doubles (what a Redis ZSET score is) carry 53 bits ~= 9.0e15 of exact
# integer range. At SCALE = 1e9 this is exact to ~9,000,000 points — four orders of magnitude
# past any real session. Deciseconds rather than milliseconds keeps the time term inside SCALE
# for sessions up to ~27 hours.
SCALE = 1_000_000_000
_MAX_DS = SCALE - 1


def encode_score(points: int, tiebreak_ds: int) -> float:
    """Pack points and a time tiebreak into one sortable float."""
    ds = max(0, min(int(tiebreak_ds), _MAX_DS))
    return float(points * SCALE + (_MAX_DS - ds))


def decode_points(composite: float) -> int:
    """Recover the points a composite encodes. Exact for all values `encode_score` produces."""
    return int(math.floor(composite / SCALE))


@dataclass(frozen=True)
class StandingEntry:
    participant_id: uuid.UUID
    display_name: str
    score: int
    correct_count: int


class LeaderboardStore(Protocol):
    async def upsert(
        self,
        session_id: uuid.UUID,
        participant_id: uuid.UUID,
        *,
        display_name: str,
        score: int,
        correct_count: int,
        tiebreak_ds: int,
    ) -> None: ...

    async def top(self, session_id: uuid.UUID, limit: int) -> list[StandingEntry]: ...
    async def rank_of(
        self, session_id: uuid.UUID, participant_id: uuid.UUID
    ) -> tuple[int, StandingEntry] | None: ...
    async def count(self, session_id: uuid.UUID) -> int: ...
    async def next_version(self, session_id: uuid.UUID) -> int: ...
    async def load(
        self, session_id: uuid.UUID, entries: list[tuple[StandingEntry, int]]
    ) -> None: ...
    async def clear(self, session_id: uuid.UUID) -> None: ...


# ── §2. Mirror, do not increment ────────────────────────────────────────────────────────────
#
# The obvious move is ZINCRBY. We use ZADD instead, writing the total Postgres just committed.
#
# The score is already computed authoritatively inside the answer transaction, so incrementing
# separately in Redis would create a second, independently-accumulating copy — and any lost or
# duplicated increment would silently diverge from the truth forever. Writing the committed
# total makes divergence self-correcting: every subsequent answer re-asserts the right number.
# Same O(log N), strictly better failure behaviour (ADR-004).


class RedisLeaderboardStore:
    """Redis ZSET implementation."""

    # Top-N needs the member ids AND their display names. Two round trips (ZREVRANGE, then
    # HMGET on the result) would put a dependent read on the broadcast path, so it is one Lua
    # script instead: server-side, atomic, one round trip.
    _TOP_N_LUA = """
    local ids = redis.call('ZREVRANGE', KEYS[1], 0, tonumber(ARGV[1]) - 1, 'WITHSCORES')
    local out = {}
    for i = 1, #ids, 2 do
      out[#out + 1] = ids[i]
      out[#out + 1] = ids[i + 1]
      out[#out + 1] = redis.call('HGET', KEYS[2], ids[i]) or ''
    end
    return out
    """

    def __init__(self, client: Any, settings: Settings) -> None:
        self._r = client
        self._settings = settings
        self._ttl = settings.redis_ttl_seconds
        self._top_n = client.register_script(self._TOP_N_LUA)

    def _zkey(self, session_id: uuid.UUID) -> str:
        return self._settings.key("lb", str(session_id))

    def _mkey(self, session_id: uuid.UUID) -> str:
        return self._settings.key("lb", str(session_id), "meta")

    def _vkey(self, session_id: uuid.UUID) -> str:
        return self._settings.key("lb", str(session_id), "ver")

    async def upsert(
        self,
        session_id: uuid.UUID,
        participant_id: uuid.UUID,
        *,
        display_name: str,
        score: int,
        correct_count: int,
        tiebreak_ds: int,
    ) -> None:
        member = str(participant_id)
        meta = orjson.dumps({"n": display_name, "c": correct_count}).decode()
        # Pipelined: ZADD + HSET + two EXPIREs go out as one round trip.
        pipe = self._r.pipeline(transaction=False)
        pipe.zadd(self._zkey(session_id), {member: encode_score(score, tiebreak_ds)})
        pipe.hset(self._mkey(session_id), member, meta)
        pipe.expire(self._zkey(session_id), self._ttl)
        pipe.expire(self._mkey(session_id), self._ttl)
        with metrics.redis_duration.labels("lb_upsert").time():
            await pipe.execute()
        metrics.redis_operations.labels("lb_upsert", "ok").inc()

    async def top(self, session_id: uuid.UUID, limit: int) -> list[StandingEntry]:
        with metrics.redis_duration.labels("lb_top").time():
            raw = await self._top_n(
                keys=[self._zkey(session_id), self._mkey(session_id)], args=[limit]
            )
        metrics.redis_operations.labels("lb_top", "ok").inc()
        return [_entry(raw[i], raw[i + 1], raw[i + 2]) for i in range(0, len(raw), 3)]

    async def rank_of(
        self, session_id: uuid.UUID, participant_id: uuid.UUID
    ) -> tuple[int, StandingEntry] | None:
        member = str(participant_id)
        # ZREVRANK / ZSCORE / HGET are independent, so a plain pipeline is enough — no
        # dependent read, so no script needed.
        pipe = self._r.pipeline(transaction=False)
        pipe.zrevrank(self._zkey(session_id), member)
        pipe.zscore(self._zkey(session_id), member)
        pipe.hget(self._mkey(session_id), member)
        with metrics.redis_duration.labels("lb_rank").time():
            rank, score, meta = await pipe.execute()
        if rank is None or score is None:
            return None
        return int(rank) + 1, _entry(member, score, meta)

    async def count(self, session_id: uuid.UUID) -> int:
        return int(await self._r.zcard(self._zkey(session_id)))

    async def next_version(self, session_id: uuid.UUID) -> int:
        key = self._vkey(session_id)
        pipe = self._r.pipeline(transaction=False)
        pipe.incr(key)
        pipe.expire(key, self._ttl)
        version, _ = await pipe.execute()
        return int(version)

    async def load(self, session_id: uuid.UUID, entries: list[tuple[StandingEntry, int]]) -> None:
        """Bulk rebuild from Postgres — the recovery path when a ZSET is lost (F5 AC-6)."""
        if not entries:
            return
        mapping = {str(e.participant_id): encode_score(e.score, ds) for e, ds in entries}
        meta = {
            str(e.participant_id): orjson.dumps(
                {"n": e.display_name, "c": e.correct_count}
            ).decode()
            for e, _ in entries
        }
        pipe = self._r.pipeline(transaction=False)
        pipe.zadd(self._zkey(session_id), mapping)
        pipe.hset(self._mkey(session_id), mapping=meta)
        pipe.expire(self._zkey(session_id), self._ttl)
        pipe.expire(self._mkey(session_id), self._ttl)
        await pipe.execute()
        metrics.leaderboard_rebuilds.inc()

    async def clear(self, session_id: uuid.UUID) -> None:
        await self._r.delete(self._zkey(session_id), self._mkey(session_id), self._vkey(session_id))


def _entry(member: str, score: Any, meta: str | None) -> StandingEntry:
    parsed = orjson.loads(meta) if meta else {}
    return StandingEntry(
        participant_id=uuid.UUID(member),
        display_name=parsed.get("n", "?"),
        score=decode_points(float(score)),
        correct_count=int(parsed.get("c", 0)),
    )


class MemoryLeaderboardStore:
    """In-process implementation with identical semantics.

    Production code on the single-instance path, not a test double (ADR-007) — which is why the
    provider test suite runs the same assertions against both implementations (docs/08 §4).
    """

    def __init__(self) -> None:
        self._data: dict[uuid.UUID, dict[uuid.UUID, tuple[float, StandingEntry]]] = {}
        self._versions: dict[uuid.UUID, int] = {}

    async def upsert(
        self,
        session_id: uuid.UUID,
        participant_id: uuid.UUID,
        *,
        display_name: str,
        score: int,
        correct_count: int,
        tiebreak_ds: int,
    ) -> None:
        entry = StandingEntry(participant_id, display_name, score, correct_count)
        self._data.setdefault(session_id, {})[participant_id] = (
            encode_score(score, tiebreak_ds),
            entry,
        )

    def _sorted(self, session_id: uuid.UUID) -> list[tuple[float, StandingEntry]]:
        # Descending composite — the same single key the ZSET sorts on, so ties break
        # identically in both implementations.
        return sorted(self._data.get(session_id, {}).values(), key=lambda kv: -kv[0])

    async def top(self, session_id: uuid.UUID, limit: int) -> list[StandingEntry]:
        return [entry for _, entry in self._sorted(session_id)[:limit]]

    async def rank_of(
        self, session_id: uuid.UUID, participant_id: uuid.UUID
    ) -> tuple[int, StandingEntry] | None:
        for index, (_, entry) in enumerate(self._sorted(session_id)):
            if entry.participant_id == participant_id:
                return index + 1, entry
        return None

    async def count(self, session_id: uuid.UUID) -> int:
        return len(self._data.get(session_id, {}))

    async def next_version(self, session_id: uuid.UUID) -> int:
        version = self._versions.get(session_id, 0) + 1
        self._versions[session_id] = version
        return version

    async def load(self, session_id: uuid.UUID, entries: list[tuple[StandingEntry, int]]) -> None:
        for entry, ds in entries:
            await self.upsert(
                session_id,
                entry.participant_id,
                display_name=entry.display_name,
                score=entry.score,
                correct_count=entry.correct_count,
                tiebreak_ds=ds,
            )

    async def clear(self, session_id: uuid.UUID) -> None:
        self._data.pop(session_id, None)
        self._versions.pop(session_id, None)


_memory_store: MemoryLeaderboardStore | None = None


def build_leaderboard_store(client: Any, settings: Settings) -> LeaderboardStore:
    """Redis when available, in-process otherwise.

    The in-process store is a process singleton so every request in this process shares one
    view — a per-request instance would silently return empty leaderboards.
    """
    global _memory_store
    if client is not None:
        return RedisLeaderboardStore(client, settings)
    if _memory_store is None:
        _memory_store = MemoryLeaderboardStore()
    return _memory_store
