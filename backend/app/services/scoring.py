"""Scoring rules (F4).

Pure functions with no I/O and no clock of their own — every input is passed in. That is what
makes the rules exhaustively unit-testable without a database, a socket, or a frozen clock, and
it is why the arithmetic here is the one part of the system covered by cheap tests.

The formula is normative in docs/02 §F4.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class ScoreResult:
    is_correct: bool
    points: int
    is_late: bool


def score_answer(
    *,
    choice_index: int,
    correct_index: int,
    elapsed_ms: int,
    time_limit_seconds: int,
    base_points: int,
    speed_bonus_max: int,
) -> ScoreResult:
    """Score one submission.

        points = 0                                      if wrong or late
        points = base + round(bonus_max * (1 - t/limit)) if correct and on time

    Linear decay rather than exponential, deliberately: a learner should be able to explain
    their own score. "Answer faster, earn up to 50 more" is explainable at a glance; a decay
    curve is not (docs/02 §F4).

    A late answer scores zero but is still *recorded* (F4 AC-6) — the answer is part of the
    audit log and of the per-question distribution regardless of whether it earned anything.
    """
    limit_ms = max(1, time_limit_seconds * 1000)
    elapsed_ms = max(0, elapsed_ms)
    is_late = elapsed_ms > limit_ms
    is_correct = choice_index == correct_index

    if not is_correct or is_late:
        return ScoreResult(is_correct=is_correct, points=0, is_late=is_late)

    ratio = 1.0 - (elapsed_ms / limit_ms)  # 1.0 instant, 0.0 at the buzzer
    bonus = round(speed_bonus_max * ratio)
    return ScoreResult(is_correct=True, points=base_points + bonus, is_late=False)


def tiebreak_deciseconds(session_started_ms: float, scored_at_ms: float) -> int:
    """Session-relative time, in deciseconds, for the leaderboard tiebreak.

    Relative to the session rather than the epoch so the value stays small enough to pack into
    the composite score without losing precision (docs/05 §3.2). Deciseconds are ample: two
    participants whose scoring events are within 100 ms of each other are a genuine photo
    finish, and either order is defensible.
    """
    delta_ms = max(0.0, scored_at_ms - session_started_ms)
    return int(delta_ms // 100)
