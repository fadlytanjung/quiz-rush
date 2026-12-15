"""Status values.

Plain string constants, stored as `String` + `CheckConstraint` — never native Postgres enums.
Adding a value to a native enum requires a migration that cannot run inside a transaction on
older servers, and removing one is close to impossible. A check constraint is a one-line
migration either way (docs/03).
"""

from __future__ import annotations

from typing import Final


class SessionStatus:
    LOBBY: Final = "lobby"
    ACTIVE: Final = "active"
    ENDED: Final = "ended"

    ALL: Final = (LOBBY, ACTIVE, ENDED)


class AnswerOutcome:
    """Metric label values for `quiz_answers_total` (docs/06 §2.3)."""

    SCORED: Final = "scored"
    DUPLICATE: Final = "duplicate"
    LATE: Final = "late"
    REJECTED: Final = "rejected"
