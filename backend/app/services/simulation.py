"""Simulated participants (docs/10 §4).

Demoing a *live* leaderboard needs more than one player, and opening six browser windows to
prove it is both tedious and unconvincing. These bots are real participants — real rows, real
answers, real scores through the same `SessionService.submit_answer` path a human uses. Nothing
about scoring is special-cased for them, which is the point: if the bots are on the leaderboard,
the leaderboard works.

They answer by subscribing to the event bus, so they react to `question_started` exactly like a
client would, rather than being driven on a timer that knows the quiz schedule.
"""

from __future__ import annotations

import asyncio
import logging
import random
import uuid
from dataclasses import dataclass, field
from typing import Any

from app.core.config import Settings
from app.db.session import session_scope
from app.providers.redis import get_redis
from app.realtime.bus import EventBus
from app.repositories.leaderboard_repo import build_leaderboard_store
from app.schemas.realtime import BusEventType

log = logging.getLogger(__name__)

NAMES = [
    "Ayu",
    "Budi",
    "Citra",
    "Dian",
    "Eko",
    "Fitri",
    "Gilang",
    "Hana",
    "Indra",
    "Joko",
    "Kartika",
    "Lestari",
    "Maya",
    "Nadia",
    "Oka",
    "Putri",
    "Rizky",
    "Sari",
    "Tono",
    "Umi",
    "Vina",
    "Wawan",
    "Yanti",
    "Zaki",
]


@dataclass
class Bot:
    participant_id: uuid.UUID
    display_name: str
    # Probability of choosing the correct option. 0.0 always wrong, 1.0 always right.
    accuracy: float
    # Mean think time in seconds before answering. Real spread comes from the jitter below.
    think_seconds: float

    def choose(self, correct_index: int, choice_count: int, rng: random.Random) -> int:
        if rng.random() < self.accuracy:
            return correct_index
        wrong = [i for i in range(choice_count) if i != correct_index]
        return rng.choice(wrong) if wrong else correct_index

    def delay(self, rng: random.Random, limit_seconds: int) -> float:
        # Jittered so every bot does not answer on the same frame — which would make the
        # leaderboard jump once instead of climbing, and would hide the coalescing behaviour
        # the demo is meant to show.
        jittered = self.think_seconds * rng.uniform(0.55, 1.6)
        # Occasionally miss the deadline entirely. A demo where nobody is ever late is a demo
        # that never exercises the late path.
        return min(jittered, limit_seconds + 1.5)


@dataclass
class Room:
    bots: list[Bot] = field(default_factory=list)
    tasks: set[asyncio.Task] = field(default_factory=set)


class SimulationService:
    """Process-local registry of bots, driven by bus events.

    Process-local is a real constraint, stated rather than hidden: with several instances, each
    would react to `question_started` and schedule its own answer for the same bot. That is
    *safe* — the `UNIQUE(participant_id, question_id)` constraint collapses the duplicates to one
    scored answer (F4 AC-3) — but the answer that wins is whichever instance got there first. For
    a demo tool that is fine, and it is a neat incidental proof that idempotency works.
    """

    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._rooms: dict[uuid.UUID, Room] = {}
        self._rng = random.Random()

    # ── registry ────────────────────────────────────────────────────────────────────────────

    def bots_for(self, session_id: uuid.UUID) -> list[Bot]:
        room = self._rooms.get(session_id)
        return list(room.bots) if room else []

    def count(self, session_id: uuid.UUID) -> int:
        return len(self.bots_for(session_id))

    def register(self, session_id: uuid.UUID, bots: list[Bot]) -> None:
        self._rooms.setdefault(session_id, Room()).bots.extend(bots)

    async def clear(self, session_id: uuid.UUID) -> None:
        room = self._rooms.pop(session_id, None)
        if room is None:
            return
        for task in room.tasks:
            task.cancel()
        if room.tasks:
            await asyncio.gather(*room.tasks, return_exceptions=True)

    def existing_names(self, session_id: uuid.UUID) -> set[str]:
        return {bot.display_name for bot in self.bots_for(session_id)}

    # ── creation ────────────────────────────────────────────────────────────────────────────

    async def add_bots(
        self,
        session_id: uuid.UUID,
        *,
        count: int,
        accuracy: float,
        think_seconds: float,
    ) -> list[Bot]:
        """Create `count` participants and register them.

        Names are taken from a pool with a numeric suffix on collision. The set of taken names is
        read from the DATABASE, not from the in-process bot registry: humans in the session hold
        names too, and `uq_participants_session_name_ci` enforces case-insensitive uniqueness
        across all of them. Seeding from the registry alone meant a session containing a human
        called Maya silently produced fewer bots than asked for — the batch caught the
        IntegrityError and moved on, so the shortfall was invisible.
        """
        from app.repositories.participant_repo import ParticipantRepo

        created: list[Bot] = []

        async with session_scope() as db:
            repo = ParticipantRepo(db)
            store = build_leaderboard_store(get_redis(), self._settings)

            # Every name already in this session, human or bot.
            taken = {
                participant.display_name.lower()
                for participant in await repo.list_for_session(session_id)
            }

            pool = list(NAMES)
            self._rng.shuffle(pool)
            for index in range(count):
                name = _unique_name(pool, index, taken)
                taken.add(name.lower())
                participant = await repo.create(session_id, name, is_bot=True)
                created.append(
                    Bot(
                        participant_id=participant.id,
                        display_name=name,
                        accuracy=accuracy,
                        think_seconds=think_seconds,
                    )
                )
            await db.commit()

            # Put them on the leaderboard immediately, so the lobby shows them arriving rather
            # than having them appear only once they score.
            for bot in created:
                await store.upsert(
                    session_id,
                    bot.participant_id,
                    display_name=bot.display_name,
                    score=0,
                    correct_count=0,
                    tiebreak_ds=0,
                )

        self.register(session_id, created)
        log.info("bots added", extra={"session_id": str(session_id), "count": len(created)})
        return created

    # ── playing ─────────────────────────────────────────────────────────────────────────────

    async def handle_bus_event(self, event: dict[str, Any]) -> None:
        """Bus subscriber: when a question opens, schedule every bot's answer."""
        if event.get("type") != BusEventType.QUESTION_STARTED:
            return
        try:
            session_id = uuid.UUID(str(event["session_id"]))
        except (KeyError, ValueError):
            return

        room = self._rooms.get(session_id)
        if not room or not room.bots:
            return

        frame = event.get("frame") or {}
        question = frame.get("question") or {}
        question_id = question.get("id")
        if not question_id:
            return

        limit = int(question.get("time_limit_seconds", 20))
        choice_count = len(question.get("choices") or [])
        if choice_count < 2:
            return

        # The bots must not know the answer from the frame — `question_started` deliberately
        # omits `correct_index` (docs/04 §4.3). They read it from the database instead, which is
        # the one privilege of running server-side.
        correct_index = await self._correct_index(uuid.UUID(question_id))
        if correct_index is None:
            return

        for bot in room.bots:
            task = asyncio.create_task(
                self._answer_later(
                    session_id, bot, uuid.UUID(question_id), correct_index, choice_count, limit
                )
            )
            room.tasks.add(task)
            task.add_done_callback(room.tasks.discard)

    async def _correct_index(self, question_id: uuid.UUID) -> int | None:
        from sqlalchemy import select

        from app.models import Question

        async with session_scope() as db:
            return await db.scalar(select(Question.correct_index).where(Question.id == question_id))

    async def _answer_later(
        self,
        session_id: uuid.UUID,
        bot: Bot,
        question_id: uuid.UUID,
        correct_index: int,
        choice_count: int,
        limit_seconds: int,
    ) -> None:
        rng = random.Random()
        await asyncio.sleep(bot.delay(rng, limit_seconds))

        from app.db.base import utcnow
        from app.realtime.bus import get_bus
        from app.services.session_service import SessionService

        try:
            async with session_scope() as db:
                service = SessionService(
                    db,
                    settings=self._settings,
                    store=build_leaderboard_store(get_redis(), self._settings),
                    bus=get_bus(),
                )
                # Exactly the path a human answer takes. No shortcut, no special casing — that
                # is what makes the bots evidence rather than decoration.
                await service.submit_answer(
                    participant_id=bot.participant_id,
                    session_id=session_id,
                    question_id=question_id,
                    choice_index=bot.choose(correct_index, choice_count, rng),
                    client_msg_id=None,
                    received_at=utcnow(),
                )
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001 — a bot failing is never worth disturbing the session
            log.debug("bot answer failed", exc_info=True)


def _unique_name(pool: list[str], index: int, taken: set[str]) -> str:
    base = pool[index % len(pool)]
    suffix = index // len(pool)
    name = base if suffix == 0 else f"{base}{suffix + 1}"
    counter = 2
    while name.lower() in taken:
        name = f"{base}{counter}"
        counter += 1
    return name


_service: SimulationService | None = None


def get_simulation() -> SimulationService:
    assert _service is not None, "simulation not initialised"
    return _service


def init_simulation(settings: Settings, bus: EventBus) -> SimulationService:
    global _service
    if _service is None:
        _service = SimulationService(settings)
        bus.subscribe(_service.handle_bus_event)
    return _service


async def reset_simulation() -> None:
    global _service
    if _service is not None:
        for session_id in list(_service._rooms):  # noqa: SLF001
            await _service.clear(session_id)
    _service = None
