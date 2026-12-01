"""Phase 1 automated tests: health, challenge generation, session rules, and attempt log."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import challenges, db
from app.main import app


@pytest.fixture()
def temp_db(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    db_file = tmp_path / "test_liveness.db"
    monkeypatch.setenv("LIVENESS_DB_PATH", str(db_file))
    db.init_db(db_file)
    return db_file


def test_health_endpoint(temp_db: Path) -> None:
    with TestClient(app) as client:
        resp = client.get("/health")
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "healthy"
    assert "timestamp" in body


def test_start_liveness_returns_randomized_challenges(temp_db: Path) -> None:
    with TestClient(app) as client:
        resp = client.post("/api/liveness/start")
    assert resp.status_code == 200
    data = resp.json()

    assert data["session_id"]
    assert data["ttl_seconds"] == challenges.DEFAULT_TTL_SECONDS
    assert len(data["challenges"]) == 3

    types = {item["type"] for item in data["challenges"]}
    assert types == {"turn_head", "blink_twice", "read_digits"}

    by_type = {item["type"]: item for item in data["challenges"]}
    assert by_type["turn_head"]["params"]["direction"] in {"left", "right"}
    assert by_type["blink_twice"]["params"]["required_blinks"] == 2
    digits = by_type["read_digits"]["params"]["digits"]
    assert len(digits) == 4 and digits.isdigit()

    # Verify persisted in SQLite
    stored = db.get_session(data["session_id"], db_path=temp_db)
    assert stored is not None
    assert stored["consumed"] is False


def test_session_validation_handles_missing_expired_and_consumed(temp_db: Path) -> None:
    # Unknown session
    ok, reason, _ = challenges.validate_session_active("non-existent", db_path=temp_db)
    assert ok is False
    assert reason == "Session not found"

    # Active -> consumed
    created = challenges.create_challenge_session(ttl_seconds=60, db_path=temp_db)
    ok, reason, session = challenges.validate_session_active(created.session_id, db_path=temp_db)
    assert ok is True
    assert reason is None
    assert session is not None

    assert db.mark_session_consumed(created.session_id, db_path=temp_db) is True
    assert db.mark_session_consumed(created.session_id, db_path=temp_db) is False
    ok, reason, _ = challenges.validate_session_active(created.session_id, db_path=temp_db)
    assert ok is False
    assert reason == "Session already consumed"

    # Expired session
    expired_time = (datetime.now(timezone.utc) - timedelta(seconds=5)).isoformat()
    db.save_session(
        session_id="expired-session",
        created_at=expired_time,
        expires_at=expired_time,
        challenges=[],
        db_path=temp_db,
    )
    ok, reason, _ = challenges.validate_session_active("expired-session", db_path=temp_db)
    assert ok is False
    assert reason == "Session expired"


def test_attempt_log_persistence_and_filtering(temp_db: Path) -> None:
    now = datetime.now(timezone.utc).isoformat()
    db.log_attempt(
        session_id="sess-pass",
        created_at=now,
        challenges=[{"type": "blink_twice"}],
        step_results=[{"type": "blink_twice", "passed": True}],
        verdict="PASS",
        confidence=0.92,
        voice_classification="HUMAN",
        voice_confidence=0.88,
        failure_reason=None,
        db_path=temp_db,
    )
    db.log_attempt(
        session_id="sess-fail",
        created_at=now,
        challenges=[{"type": "read_digits"}],
        step_results=[{"type": "read_digits", "passed": False}],
        verdict="FAIL",
        confidence=0.25,
        voice_classification="AI_GENERATED",
        voice_confidence=0.81,
        failure_reason="Spoken digits mismatch",
        db_path=temp_db,
    )

    with TestClient(app) as client:
        all_resp = client.get("/api/attempts")
        pass_resp = client.get("/api/attempts?verdict=PASS")
        fail_resp = client.get("/api/attempts?verdict=FAIL")

    assert all_resp.status_code == 200
    assert all_resp.json()["count"] == 2
    # Newest first
    assert all_resp.json()["attempts"][0]["session_id"] == "sess-fail"

    assert pass_resp.status_code == 200
    assert pass_resp.json()["count"] == 1
    assert pass_resp.json()["attempts"][0]["verdict"] == "PASS"

    assert fail_resp.status_code == 200
    assert fail_resp.json()["count"] == 1
    assert fail_resp.json()["attempts"][0]["failure_reason"] == "Spoken digits mismatch"

    with TestClient(app) as client:
        del_resp = client.delete("/api/attempts")
        after_resp = client.get("/api/attempts")

    assert del_resp.status_code == 200
    assert del_resp.json() == {"status": "cleared", "deleted": 2}
    assert after_resp.status_code == 200
    assert after_resp.json()["count"] == 0
