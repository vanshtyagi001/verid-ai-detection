"""Phase 3 automated tests: deterministic WAV voice anti-spoof and digit matching."""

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
from app.voice_detector import analyze_voice_wav, match_spoken_digits


def _make_wav_bytes(samples: np.ndarray, sr: int = 16000) -> bytes:
    pcm = np.clip(samples * 32767.0, -32768, 32767).astype(np.int16)
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(pcm.tobytes())
    return buf.getvalue()


@pytest.fixture()
def temp_db(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    db_file = tmp_path / "test_phase3.db"
    monkeypatch.setenv("LIVENESS_DB_PATH", str(db_file))
    db.init_db(db_file)
    return db_file


def test_analyze_voice_wav_is_deterministic_and_rejects_silence() -> None:
    sr = 16000
    t = np.linspace(0, 1.2, int(sr * 1.2), endpoint=False)
    # Natural-like speech envelope (syllable bursts + harmonics)
    envelope = 0.5 * (1.0 + np.sin(2 * np.pi * 3.0 * t))
    speech = envelope * (
        0.5 * np.sin(2 * np.pi * 165 * t)
        + 0.25 * np.sin(2 * np.pi * 330 * t)
        + 0.1 * np.sin(2 * np.pi * 660 * t)
    )
    wav_bytes = _make_wav_bytes(speech, sr)

    res1 = analyze_voice_wav(wav_bytes)
    res2 = analyze_voice_wav(wav_bytes)
    assert res1["classification"] == res2["classification"]
    assert res1["confidence"] == res2["confidence"]
    assert res1["classification"] in {"HUMAN", "AI_GENERATED"}
    assert res1["duration_sec"] == pytest.approx(1.2, abs=0.02)

    silent_wav = _make_wav_bytes(np.zeros(sr, dtype=np.float32), sr)
    with pytest.raises(ValueError, match="silent"):
        analyze_voice_wav(silent_wav)

    short_wav = _make_wav_bytes(np.ones(int(sr * 0.1), dtype=np.float32) * 0.2, sr)
    with pytest.raises(ValueError, match="too short"):
        analyze_voice_wav(short_wav)


def test_match_spoken_digits_handles_words_and_numerals() -> None:
    exact_words = match_spoken_digits("4927", "four nine two seven")
    assert exact_words["matched"] is True
    assert exact_words["score"] == 1.0
    assert exact_words["normalized_transcript"] == "4927"

    spaced_numerals = match_spoken_digits("0123", "oh 1 2 3")
    assert spaced_numerals["matched"] is True
    assert spaced_numerals["normalized_transcript"] == "0123"

    mismatch = match_spoken_digits("4927", "eight five zero one")
    assert mismatch["matched"] is False
    assert mismatch["score"] < 0.75


def test_analyze_voice_endpoint(temp_db: Path) -> None:
    sr = 16000
    t = np.linspace(0, 1.0, sr, endpoint=False)
    signal = 0.4 * np.sin(2 * np.pi * 180 * t) * (0.5 + 0.5 * np.sin(2 * np.pi * 4 * t))
    b64 = base64.b64encode(_make_wav_bytes(signal, sr)).decode("ascii")

    with TestClient(app) as client:
        ok_resp = client.post(
            "/api/liveness/analyze-voice",
            json={
                "audio_base64": b64,
                "expected_digits": "7391",
                "transcript": "seven three nine one",
            },
        )
        silent_b64 = base64.b64encode(_make_wav_bytes(np.zeros(sr), sr)).decode("ascii")
        bad_resp = client.post(
            "/api/liveness/analyze-voice",
            json={
                "audio_base64": silent_b64,
                "expected_digits": "7391",
                "transcript": "",
            },
        )

    assert ok_resp.status_code == 200
    data = ok_resp.json()
    assert data["voice_classification"] in {"HUMAN", "AI_GENERATED"}
    assert data["digit_match"] is True
    assert data["normalized_transcript"] == "7391"

    assert bad_resp.status_code == 400
