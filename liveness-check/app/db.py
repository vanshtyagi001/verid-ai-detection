"""SQLite persistence for challenge sessions and liveness attempt logs."""

from __future__ import annotations

import json
import os
import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

DEFAULT_DB_PATH = Path(__file__).resolve().parent.parent / "data" / "liveness.db"


def resolve_db_path(db_path: str | Path | None = None) -> Path:
    """Resolve the SQLite database path, honoring LIVENESS_DB_PATH when unset."""
    if db_path is not None:
        return Path(db_path)
    env_path = os.environ.get("LIVENESS_DB_PATH")
    if env_path:
        return Path(env_path)
    return DEFAULT_DB_PATH


@contextmanager
def _connect(db_path: str | Path | None = None) -> Iterator[sqlite3.Connection]:
    """Open a SQLite connection with row factory and ensure cleanup."""
    target = resolve_db_path(db_path)
    target.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(target), check_same_thread=False)
    conn.row_factory = sqlite3.Row
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def init_db(db_path: str | Path | None = None) -> None:
    """Create the sessions and attempts tables if they do not exist."""
    with _connect(db_path) as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS sessions (
                session_id TEXT PRIMARY KEY,
                created_at TEXT NOT NULL,
                expires_at TEXT NOT NULL,
                challenges_json TEXT NOT NULL,
                consumed INTEGER NOT NULL DEFAULT 0
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS attempts (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                session_id TEXT NOT NULL,
                created_at TEXT NOT NULL,
                challenges_json TEXT NOT NULL,
                step_results_json TEXT NOT NULL,
                verdict TEXT NOT NULL CHECK (verdict IN ('PASS', 'FAIL')),
                confidence REAL NOT NULL,
                voice_classification TEXT,
                voice_confidence REAL,
                failure_reason TEXT
            )
            """
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_attempts_created_at ON attempts(created_at DESC)"
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS meeting_events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                room_id TEXT NOT NULL,
                created_at TEXT NOT NULL,
                event_type TEXT NOT NULL CHECK (event_type IN ('challenge', 'voice_sample')),
                prompt TEXT NOT NULL,
                verdict TEXT NOT NULL,
                confidence REAL,
                details_json TEXT NOT NULL
            )
            """
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_meeting_events_room ON meeting_events(room_id, id DESC)"
        )


def save_session(
    session_id: str,
    created_at: str,
    expires_at: str,
    challenges: list[dict[str, Any]],
    db_path: str | Path | None = None,
) -> None:
    """Persist a newly generated challenge session."""
    with _connect(db_path) as conn:
        conn.execute(
            """
            INSERT INTO sessions (session_id, created_at, expires_at, challenges_json, consumed)
            VALUES (?, ?, ?, ?, 0)
            """,
            (session_id, created_at, expires_at, json.dumps(challenges)),
        )


def get_session(
    session_id: str,
    db_path: str | Path | None = None,
) -> dict[str, Any] | None:
    """Fetch a challenge session by ID, or None if not found."""
    with _connect(db_path) as conn:
        row = conn.execute(
            "SELECT * FROM sessions WHERE session_id = ?",
            (session_id,),
        ).fetchone()
        if row is None:
            return None
        return {
            "session_id": row["session_id"],
            "created_at": row["created_at"],
            "expires_at": row["expires_at"],
            "challenges": json.loads(row["challenges_json"]),
            "consumed": bool(row["consumed"]),
        }


def mark_session_consumed(
    session_id: str,
    db_path: str | Path | None = None,
) -> bool:
    """Mark an unconsumed session as consumed. Returns True if updated."""
    with _connect(db_path) as conn:
        cursor = conn.execute(
            "UPDATE sessions SET consumed = 1 WHERE session_id = ? AND consumed = 0",
            (session_id,),
        )
        return cursor.rowcount > 0


def log_attempt(
    *,
    session_id: str,
    created_at: str,
    challenges: list[dict[str, Any]],
    step_results: list[dict[str, Any]],
    verdict: str,
    confidence: float,
    voice_classification: str | None = None,
    voice_confidence: float | None = None,
    failure_reason: str | None = None,
    db_path: str | Path | None = None,
) -> int:
    """Insert a liveness verification attempt and return its row ID."""
    with _connect(db_path) as conn:
        cursor = conn.execute(
            """
            INSERT INTO attempts (
                session_id,
                created_at,
                challenges_json,
                step_results_json,
                verdict,
                confidence,
                voice_classification,
                voice_confidence,
                failure_reason
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                session_id,
                created_at,
                json.dumps(challenges),
                json.dumps(step_results),
                verdict,
                float(confidence),
                voice_classification,
                voice_confidence,
                failure_reason,
            ),
        )
        return int(cursor.lastrowid)


def list_attempts(
    limit: int = 50,
    verdict: str | None = None,
    db_path: str | Path | None = None,
) -> list[dict[str, Any]]:
    """Return recent liveness attempts ordered newest-first."""
    query = "SELECT * FROM attempts"
    params: list[Any] = []
    if verdict in ("PASS", "FAIL"):
        query += " WHERE verdict = ?"
        params.append(verdict)
    query += " ORDER BY id DESC LIMIT ?"
    params.append(max(1, min(limit, 200)))

    with _connect(db_path) as conn:
        rows = conn.execute(query, params).fetchall()

    return [
        {
            "id": row["id"],
            "session_id": row["session_id"],
            "created_at": row["created_at"],
            "challenges": json.loads(row["challenges_json"]),
            "step_results": json.loads(row["step_results_json"]),
            "verdict": row["verdict"],
            "confidence": row["confidence"],
            "voice_classification": row["voice_classification"],
            "voice_confidence": row["voice_confidence"],
            "failure_reason": row["failure_reason"],
        }
        for row in rows
    ]


def clear_attempts(db_path: str | Path | None = None) -> int:
    """Delete all rows from the attempts table and return the removed count."""
    with _connect(db_path) as conn:
        cursor = conn.execute("DELETE FROM attempts")
        return int(cursor.rowcount)


def log_meeting_event(
    *,
    room_id: str,
    created_at: str,
    event_type: str,
    prompt: str,
    verdict: str,
    confidence: float | None = None,
    details: dict[str, Any] | None = None,
    db_path: str | Path | None = None,
) -> int:
    """Persist a meeting challenge or passive voice-sample event."""
    with _connect(db_path) as conn:
        cursor = conn.execute(
            """
            INSERT INTO meeting_events (
                room_id, created_at, event_type, prompt, verdict, confidence, details_json
            ) VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                room_id,
                created_at,
                event_type,
                prompt,
                verdict,
                confidence,
                json.dumps(details or {}),
            ),
        )
        return int(cursor.lastrowid)


def list_meeting_events(
    room_id: str,
    limit: int = 50,
    db_path: str | Path | None = None,
) -> list[dict[str, Any]]:
    """Return recent meeting events for a room ordered newest-first."""
    with _connect(db_path) as conn:
        rows = conn.execute(
            """
            SELECT * FROM meeting_events
            WHERE room_id = ?
            ORDER BY id DESC
            LIMIT ?
            """,
            (room_id, max(1, min(limit, 200))),
        ).fetchall()

    return [
        {
            "id": row["id"],
            "room_id": row["room_id"],
            "created_at": row["created_at"],
            "event_type": row["event_type"],
            "prompt": row["prompt"],
            "verdict": row["verdict"],
            "confidence": row["confidence"],
            "details": json.loads(row["details_json"]),
        }
        for row in rows
    ]
