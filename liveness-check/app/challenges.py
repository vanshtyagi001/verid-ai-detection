"""Randomized anti-replay challenge generator and session validator."""

from __future__ import annotations

import os
import secrets
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from app import db
from app.models import ChallengeItem, StartChallengeResponse

DEFAULT_TTL_SECONDS = int(os.environ.get("CHALLENGE_TTL_SECONDS", "60"))


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def generate_challenges() -> list[ChallengeItem]:
    """Generate a shuffled 3-step liveness challenge sequence."""
    direction = secrets.choice(["left", "right"])
    digits = "".join(str(secrets.randbelow(10)) for _ in range(4))
    spaced_digits = " ".join(digits)

    items = [
        ChallengeItem(
            id=f"ch_{uuid.uuid4().hex[:8]}",
            type="turn_head",
            instruction=f"Turn your head {direction} clearly, then look back",
            ttl_seconds=10,
            params={"direction": direction, "min_yaw_deg": 18},
        ),
        ChallengeItem(
            id=f"ch_{uuid.uuid4().hex[:8]}",
            type="blink_twice",
            instruction="Blink twice naturally",
            ttl_seconds=10,
            params={"required_blinks": 2},
        ),
        ChallengeItem(
            id=f"ch_{uuid.uuid4().hex[:8]}",
            type="read_digits",
            instruction=f"Read these digits aloud: {spaced_digits}",
            ttl_seconds=15,
            params={"digits": digits, "display": spaced_digits},
        ),
    ]

    # Fisher-Yates shuffle using cryptographically strong RNG
    for i in range(len(items) - 1, 0, -1):
        j = secrets.randbelow(i + 1)
        items[i], items[j] = items[j], items[i]

    return items


def create_challenge_session(
    ttl_seconds: int = DEFAULT_TTL_SECONDS,
    db_path: str | Path | None = None,
) -> StartChallengeResponse:
    """Create, persist, and return a new timed liveness challenge session."""
    now = _utc_now()
    expires_at = now + timedelta(seconds=ttl_seconds)
    session_id = str(uuid.uuid4())
    challenges = generate_challenges()

    db.save_session(
        session_id=session_id,
        created_at=now.isoformat(),
        expires_at=expires_at.isoformat(),
        challenges=[c.model_dump() for c in challenges],
        db_path=db_path,
    )

    return StartChallengeResponse(
        session_id=session_id,
        expires_at=expires_at.isoformat(),
        ttl_seconds=ttl_seconds,
        challenges=challenges,
    )


def validate_session_active(
    session_id: str,
    db_path: str | Path | None = None,
) -> tuple[bool, str | None, dict[str, Any] | None]:
    """Check whether a session exists, is unconsumed, and has not expired."""
    session = db.get_session(session_id, db_path=db_path)
    if session is None:
        return False, "Session not found", None
    if session["consumed"]:
        return False, "Session already consumed", session

    expires_at = datetime.fromisoformat(session["expires_at"])
    if expires_at.tzinfo is None:
        expires_at = expires_at.replace(tzinfo=timezone.utc)
    if _utc_now() > expires_at:
        return False, "Session expired", session

    return True, None, session
