"""Precision & forensic analysis tests: per-task TTLs, 3D pose/blink/sync gates, and SciPy DSP."""

from __future__ import annotations

import base64
import io
import wave
from pathlib import Path

import numpy as np
import pytest
from fastapi.testclient import TestClient

from app import db
from app.main import app
from app.voice_detector import analyze_voice_wav


def _make_natural_speech_wav_b64(sr: int = 16000) -> str:
    total = int(sr * 1.6)
    t = np.linspace(0, 1.6, total, endpoint=False)
    envelope = np.zeros_like(t)
    for start_sec in (0.1, 0.45, 0.85, 1.25):
        mask = (t >= start_sec) & (t < start_sec + 0.14)
        envelope[mask] = np.hanning(int(np.sum(mask)))

    # Modulated F0 (natural pitch variation + slight vibrato)
    phase = 2 * np.pi * (135 * t + 4.0 * np.sin(2 * np.pi * 2.5 * t))
    speech = envelope * (
        0.65 * np.sin(phase)
        + 0.25 * np.sin(2 * phase)
        + 0.10 * np.sin(3 * phase)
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
    db_file = tmp_path / "test_precision.db"
    monkeypatch.setenv("LIVENESS_DB_PATH", str(db_file))
    db.init_db(db_file)
    return db_file


def test_challenges_include_per_task_ttl(temp_db: Path) -> None:
    with TestClient(app) as client:
        data = client.post("/api/liveness/start").json()
    ttls = {ch["type"]: ch["ttl_seconds"] for ch in data["challenges"]}
    assert ttls["turn_head"] == 10
    assert ttls["blink_twice"] == 10
    assert ttls["read_digits"] == 15


def test_forensic_acoustic_features_populated() -> None:
    wav_bytes = base64.b64decode(_make_natural_speech_wav_b64())
    res = analyze_voice_wav(wav_bytes)
    feats = res["features"]
    for key in ("f0_mean_hz", "f0_cv", "pitch_jitter", "shimmer", "mfcc_var", "spectral_flux"):
        assert key in feats
    assert feats["f0_mean_hz"] > 70.0


def test_verifier_enforces_3d_pose_blink_duration_and_lip_sync(temp_db: Path) -> None:
    wav_b64 = _make_natural_speech_wav_b64()
    with TestClient(app) as client:
        start = client.post("/api/liveness/start").json()
        proofs = []
        digits = ""
        for ch in start["challenges"]:
            if ch["type"] == "turn_head":
                yaw_deg = 24.5 if ch["params"]["direction"] == "left" else -24.5
                proofs.append({
                    "challenge_id": ch["id"],
                    "type": "turn_head",
                    "passed": True,
                    "metrics": {"peak_yaw_deg": yaw_deg, "max_roll_deg": 4.2, "hold_ms": 310},
                })
            elif ch["type"] == "blink_twice":
                proofs.append({
                    "challenge_id": ch["id"],
                    "type": "blink_twice",
                    "passed": True,
                    "metrics": {"blink_count": 2, "blink_durations_ms": [180, 210], "min_ear": 0.14},
                })
            else:
                digits = ch["params"]["digits"]
                proofs.append({
                    "challenge_id": ch["id"],
                    "type": "read_digits",
                    "passed": True,
                    "metrics": {"mar_active_frames": 18, "lip_audio_sync": 0.85},
                })

        ok_resp = client.post(
            "/api/liveness/verify",
            json={
                "session_id": start["session_id"],
                "step_proofs": proofs,
                "audio_base64": wav_b64,
                "transcript": " ".join(digits),
            },
        )
        assert ok_resp.status_code == 200
        body = ok_resp.json()
        assert body["verdict"] == "PASS"
        assert "head_pose" in body["analysis"]
        assert "blink_physics" in body["analysis"]
        assert "speech_sync" in body["analysis"]
        assert "voice_forensics" in body["analysis"]

        # Reject zero lip-audio sync
        start2 = client.post("/api/liveness/start").json()
        bad_proofs = []
        digits2 = ""
        for ch in start2["challenges"]:
            if ch["type"] == "turn_head":
                yaw_deg = 24.5 if ch["params"]["direction"] == "left" else -24.5
                bad_proofs.append({
                    "challenge_id": ch["id"],
                    "type": "turn_head",
                    "passed": True,
                    "metrics": {"peak_yaw_deg": yaw_deg, "max_roll_deg": 4.0, "hold_ms": 300},
                })
            elif ch["type"] == "blink_twice":
                bad_proofs.append({
                    "challenge_id": ch["id"],
                    "type": "blink_twice",
                    "passed": True,
                    "metrics": {"blink_count": 2, "blink_durations_ms": [180, 210], "min_ear": 0.14},
                })
            else:
                digits2 = ch["params"]["digits"]
                bad_proofs.append({
                    "challenge_id": ch["id"],
                    "type": "read_digits",
                    "passed": True,
                    "metrics": {"mar_active_frames": 18, "lip_audio_sync": 0.05},
                })

        bad_resp = client.post(
            "/api/liveness/verify",
            json={
                "session_id": start2["session_id"],
                "step_proofs": bad_proofs,
                "audio_base64": wav_b64,
                "transcript": " ".join(digits2),
            },
        )
        assert bad_resp.status_code == 200
        assert bad_resp.json()["verdict"] == "FAIL"
        assert "sync" in bad_resp.json()["failure_reason"].lower()


def test_empty_or_wrong_digits_fail_without_lip_bypass(
    temp_db: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Ensure server STT returns empty (simulating non-speech / wrong sound)
    monkeypatch.setattr("app.verifier.transcribe_digits_audio", lambda y, sr=16000: "")
    wav_b64 = _make_natural_speech_wav_b64()

    with TestClient(app) as client:
        start = client.post("/api/liveness/start").json()
        proofs = []
        digits = ""
        for ch in start["challenges"]:
            if ch["type"] == "turn_head":
                yaw_deg = 24.5 if ch["params"]["direction"] == "left" else -24.5
                proofs.append({
                    "challenge_id": ch["id"],
                    "type": "turn_head",
                    "passed": True,
                    "metrics": {"peak_yaw_deg": yaw_deg, "max_roll_deg": 4.0, "hold_ms": 300},
                })
            elif ch["type"] == "blink_twice":
                proofs.append({
                    "challenge_id": ch["id"],
                    "type": "blink_twice",
                    "passed": True,
                    "metrics": {"blink_count": 2, "blink_durations_ms": [180, 210], "min_ear": 0.14},
                })
            else:
                digits = ch["params"]["digits"]
                proofs.append({
                    "challenge_id": ch["id"],
                    "type": "read_digits",
                    "passed": True,
                    "metrics": {"mar_active_frames": 25, "lip_audio_sync": 0.9},
                })

        # Empty transcript + active lips MUST FAIL (no bypass!)
        empty_resp = client.post(
            "/api/liveness/verify",
            json={
                "session_id": start["session_id"],
                "step_proofs": proofs,
                "audio_base64": wav_b64,
                "transcript": "",
            },
        )
        assert empty_resp.status_code == 200
        empty_body = empty_resp.json()
        assert empty_body["verdict"] == "FAIL"
        assert "did not match" in empty_body["failure_reason"].lower()

        # Wrong digits MUST FAIL
        wrong_digits = "9999" if digits != "9999" else "0000"
        start2 = client.post("/api/liveness/start").json()
        proofs2 = []
        for ch in start2["challenges"]:
            if ch["type"] == "turn_head":
                yaw_deg = 24.5 if ch["params"]["direction"] == "left" else -24.5
                proofs2.append({
                    "challenge_id": ch["id"],
                    "type": "turn_head",
                    "passed": True,
                    "metrics": {"peak_yaw_deg": yaw_deg, "max_roll_deg": 4.0, "hold_ms": 300},
                })
            elif ch["type"] == "blink_twice":
                proofs2.append({
                    "challenge_id": ch["id"],
                    "type": "blink_twice",
                    "passed": True,
                    "metrics": {"blink_count": 2, "blink_durations_ms": [180, 210], "min_ear": 0.14},
                })
            else:
                proofs2.append({
                    "challenge_id": ch["id"],
                    "type": "read_digits",
                    "passed": True,
                    "metrics": {"mar_active_frames": 25, "lip_audio_sync": 0.9},
                })

        wrong_resp = client.post(
            "/api/liveness/verify",
            json={
                "session_id": start2["session_id"],
                "step_proofs": proofs2,
                "audio_base64": wav_b64,
                "transcript": wrong_digits,
            },
        )
        assert wrong_resp.status_code == 200
        assert wrong_resp.json()["verdict"] == "FAIL"
