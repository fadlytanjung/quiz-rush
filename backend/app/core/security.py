"""Credentials: participant tokens and host tokens.

This is the *only* module that mints or verifies a credential. That is the point — the challenge
mocks identity, and keeping the boundary in one file means swapping in a real identity provider
is a change here and nowhere else (docs/00 §1.2).

Deliberately not JWTs. There is no third party to federate with, and a signed-payload token in
40 lines has no algorithm-confusion surface, no library CVE stream, and nothing to misconfigure.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets
import time
import uuid
from dataclasses import dataclass

from app.core.config import Settings
from app.core.errors import unauthenticated

_PARTICIPANT_PREFIX = "pt_"
_HOST_PREFIX = "ht_"


def _b64e(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def _b64d(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


@dataclass(frozen=True)
class ParticipantClaims:
    participant_id: uuid.UUID
    session_id: uuid.UUID
    expires_at: int


def mint_participant_token(
    participant_id: uuid.UUID, session_id: uuid.UUID, settings: Settings
) -> str:
    payload = {
        "p": str(participant_id),
        "s": str(session_id),
        "exp": int(time.time()) + settings.participant_token_ttl_seconds,
    }
    body = _b64e(json.dumps(payload, separators=(",", ":")).encode())
    sig = _sign(body, settings)
    return f"{_PARTICIPANT_PREFIX}{body}.{sig}"


def verify_participant_token(token: str, settings: Settings) -> ParticipantClaims:
    """Verify signature and expiry. Raises `unauthenticated` (fatal) on any problem."""
    if not token or not token.startswith(_PARTICIPANT_PREFIX):
        raise unauthenticated()
    try:
        body, sig = token[len(_PARTICIPANT_PREFIX) :].split(".", 1)
    except ValueError:
        raise unauthenticated() from None

    # compare_digest, not ==, so a mismatch takes constant time.
    if not hmac.compare_digest(sig, _sign(body, settings)):
        raise unauthenticated()

    try:
        payload = json.loads(_b64d(body))
        claims = ParticipantClaims(
            participant_id=uuid.UUID(payload["p"]),
            session_id=uuid.UUID(payload["s"]),
            expires_at=int(payload["exp"]),
        )
    except (ValueError, KeyError, TypeError):
        raise unauthenticated() from None

    if claims.expires_at < time.time():
        raise unauthenticated("Your session token expired. Re-join the quiz.")
    return claims


def _sign(body: str, settings: Settings) -> str:
    return _b64e(hmac.new(settings.app_secret.encode(), body.encode(), hashlib.sha256).digest())


# ── Admin tokens ────────────────────────────────────────────────────────────────────────────
# Same HMAC construction as participant tokens, different prefix so one can never be presented
# as the other. Admin identity is mocked exactly like participant identity — a single shared
# password — and this module stays the one place a real IdP would be wired in.

_ADMIN_PREFIX = "ad_"


def verify_admin_password(candidate: str, settings: Settings) -> bool:
    """Constant-time comparison. Returns False when admin is disabled, so an empty configured
    password can never be matched by an empty submitted one."""
    if not settings.admin_enabled:
        return False
    return hmac.compare_digest(candidate or "", settings.admin_password)


def mint_admin_token(settings: Settings) -> str:
    payload = {"r": "admin", "exp": int(time.time()) + settings.admin_token_ttl_seconds}
    body = _b64e(json.dumps(payload, separators=(",", ":")).encode())
    return f"{_ADMIN_PREFIX}{body}.{_sign(body, settings)}"


def verify_admin_token(token: str | None, settings: Settings) -> bool:
    if not token or not token.startswith(_ADMIN_PREFIX):
        return False
    try:
        body, sig = token[len(_ADMIN_PREFIX) :].split(".", 1)
    except ValueError:
        return False
    if not hmac.compare_digest(sig, _sign(body, settings)):
        return False
    try:
        payload = json.loads(_b64d(body))
    except ValueError:
        return False
    return payload.get("r") == "admin" and int(payload.get("exp", 0)) >= time.time()


# ── Host tokens ─────────────────────────────────────────────────────────────────────────────
# Opaque random bearer credentials. We store only the hash, so a database dump does not hand
# over control of every live session (docs/03 §2.3).


def mint_host_token() -> str:
    return _HOST_PREFIX + _b64e(secrets.token_bytes(32))


def hash_host_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def verify_host_token(token: str | None, expected_hash: str) -> bool:
    if not token:
        return False
    return hmac.compare_digest(hash_host_token(token), expected_hash)


# ── Join codes ──────────────────────────────────────────────────────────────────────────────
# Unambiguous alphabet: no 0/O, no 1/I/L. A join code gets read aloud across a room, so the
# characters people mishear are simply not in it. 31 chars ^ 6 places ≈ 887M combinations.

JOIN_CODE_ALPHABET = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"
JOIN_CODE_LENGTH = 6


def generate_join_code() -> str:
    return "".join(secrets.choice(JOIN_CODE_ALPHABET) for _ in range(JOIN_CODE_LENGTH))


def normalise_join_code(code: str) -> str:
    """Codes are stored uppercase and compared uppercase (F1 AC-6)."""
    return code.strip().upper()
