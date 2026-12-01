"""Phase 4 automated tests: unified /api/liveness/verify, replay/expiry, and attempt log."""

from __future__ import annotations

import base64
import io
import wave
from datetime import datetime, timedelta, timezone
from pathlib import Path

import numpy as np
import pytest
from fastapi.testclient import TestClient

from app import db
from app.main import app


def _make_human_like_wav_b64(sr: int = 16000) -> str:
    # Model 4 spoken digit bursts (0.15s each) separated by 0.2s natural pauses
    total = int(sr * 1.6)
    t = np.linspace(0, 1.6, total, endpoint=False)
    envelope = np.zeros_like(t)
    for start_sec in (0.1, 0.45, 0.85, 1.25):
        mask = (t >= start_sec) & (t < start_sec + 0.14)
        envelope[mask] = np.hanning(int(np.sum(mask)))

    speech = envelope * (
        0.65 * np.sin(2 * np.pi * 135 * t)
        + 0.25 * np.sin(2 * np.pi * 270 * t)
        + 0.10 * np.sin(2 * np.pi * 405 * t)
    )
    pcm = np.clip(speech * 32767.0, -32768, 32767).astype(np.int16)
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(pcm.tobytes())
    return base64.b64encode(buf.getvalue()).decode("ascii")


@pytest.fixture()
def temp_db(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    db_file = tmp_path / "test_phase4.db"
    monkeypatch.setenv("LIVENESS_DB_PATH", str(db_file))
    db.init_db(db_file)
    return db_file


def _build_valid_proofs(challenges_list: list[dict]) -> tuple[list[dict], str]:
    proofs = []
    expected_digits = ""
    for ch in challenges_list:
        if ch["type"] == "turn_head":
            yaw = 0.78 if ch["params"]["direction"] == "left" else 0.22
            proofs.append(
                {
                    "challenge_id": ch["id"],
                    "type": "turn_head",
                    "passed": True,
                    "metrics": {"peak_yaw": yaw},
                }
            )
        elif ch["type"] == "blink_twice":
            proofs.append(
                {
                    "challenge_id": ch["id"],
                    "type": "blink_twice",
                    "passed": True,
                    "metrics": {"blink_count": 2},
                }
            )
        elif ch["type"] == "read_digits":
            expected_digits = ch["params"]["digits"]
            proofs.append(
                {
                    "challenge_id": ch["id"],
                    "type": "read_digits",
                    "passed": True,
                    "metrics": {"mar_active_frames": 18},
                }
            )
    return proofs, expected_digits


def test_verify_pass_and_replay_blocked(temp_db: Path) -> None:
    wav_b64 = _make_human_like_wav_b64()
    with TestClient(app) as client:
        start = client.post("/api/liveness/start").json()
        proofs, digits = _build_valid_proofs(start["challenges"])

        verify_resp = client.post(
            "/api/liveness/verify",
            json={
                "session_id": start["session_id"],
                "step_proofs": proofs,
                "audio_base64": wav_b64,
                "transcript": " ".join(digits),
            },
        )
        assert verify_resp.status_code == 200
        body = verify_resp.json()
        assert body["verdict"] == "PASS"
        assert body["confidence"] >= 0.65
        assert body["voice_classification"] == "HUMAN"
        assert body["digit_match"] is True

        # Replay same session_id -> blocked & logged as FAIL
        replay_resp = client.post(
            "/api/liveness/verify",
            json={
                "session_id": start["session_id"],
                "step_proofs": proofs,
                "audio_base64": wav_b64,
                "transcript": " ".join(digits),
            },
        )
        assert replay_resp.status_code == 200
        replay_body = replay_resp.json()
        assert replay_body["verdict"] == "FAIL"
        assert "Replay detected" in replay_body["failure_reason"]

        attempts_resp = client.get("/api/attempts")
        assert attempts_resp.status_code == 200
        assert attempts_resp.json()["count"] == 2


def test_verify_expired_session_fails_and_logs(temp_db: Path) -> None:
    past = (datetime.now(timezone.utc) - timedelta(seconds=10)).isoformat()
    db.save_session(
        session_id="expired-sess-1",
        created_at=past,
        expires_at=past,
        challenges=[],
        db_path=temp_db,
    )

    with TestClient(app) as client:
        resp = client.post(
            "/api/liveness/verify",
            json={"session_id": "expired-sess-1", "step_proofs": []},
        )
        assert resp.status_code == 200
        data = resp.json()
        assert data["verdict"] == "FAIL"
        assert data["failure_reason"] == "Session expired"


def test_verify_incomplete_blink_fails(temp_db: Path) -> None:
    wav_b64 = _make_human_like_wav_b64()
    with TestClient(app) as client:
        start = client.post("/api/liveness/start").json()
        proofs, digits = _build_valid_proofs(start["challenges"])
        for p in proofs:
            if p["type"] == "blink_twice":
                p["metrics"]["blink_count"] = 1

        resp = client.post(
            "/api/liveness/verify",
            json={
                "session_id": start["session_id"],
                "step_proofs": proofs,
                "audio_base64": wav_b64,
                "transcript": " ".join(digits),
            },
        )
        assert resp.status_code == 200
        data = resp.json()
        assert data["verdict"] == "FAIL"
        assert "1/2 blinks" in data["failure_reason"]
