"""Automated tests for Section 3: /meeting page, room creation, WebSocket challenges, and passive voice sampling."""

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


def _make_speech_wav_b64(sr: int = 16000) -> str:
    total = int(sr * 1.4)
    t = np.linspace(0, 1.4, total, endpoint=False)
    env = np.zeros_like(t)
    for start in (0.1, 0.45, 0.85):
        mask = (t >= start) & (t < start + 0.16)
        env[mask] = np.hanning(int(np.sum(mask)))
    speech = env * (0.65 * np.sin(2 * np.pi * 140 * t) + 0.25 * np.sin(2 * np.pi * 280 * t))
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
    db_file = tmp_path / "test_meeting.db"
    monkeypatch.setenv("LIVENESS_DB_PATH", str(db_file))
    db.init_db(db_file)
    return db_file


def test_meeting_page_and_assets_served(temp_db: Path) -> None:
    with TestClient(app) as client:
        page = client.get("/meeting")
        gestures = client.get("/static/gestures.js")
        meeting_js = client.get("/static/meeting.js")

    assert page.status_code == 200
    assert "Host-monitored live meeting." in page.text
    assert gestures.status_code == 200
    assert meeting_js.status_code == 200


def test_meeting_room_websocket_challenge_and_voice_sample(temp_db: Path) -> None:
    wav_b64 = _make_speech_wav_b64()
    with TestClient(app) as client:
        created = client.post("/api/meeting/create").json()
        room_id = created["room_id"]
        assert room_id.startswith("verid-")
        assert f"room={room_id}&role=host" in created["host_url"]
        assert f"room={room_id}&role=guest" in created["guest_url"]

        with client.websocket_connect(f"/ws/meeting/{room_id}/host") as host_ws:
            with client.websocket_connect(f"/ws/meeting/{room_id}/guest") as guest_ws:
                # Host receives peer_joined; Guest receives peer_present
                assert host_ws.receive_json()["type"] == "peer_joined"
                assert guest_ws.receive_json()["type"] == "peer_present"

                # Host triggers a finger challenge
                host_ws.send_json({"type": "trigger_challenge", "category": "fingers", "ttl_seconds": 15})
                host_msg = host_ws.receive_json()
                guest_msg = guest_ws.receive_json()
                assert host_msg["type"] == "challenge_issued"
                assert guest_msg["type"] == "challenge_issued"
                ch = guest_msg["challenge"]
                assert ch["type"] == "show_fingers"
                assert 1 <= ch["params"]["target_fingers"] <= 5

                # Guest completes and reports result
                guest_ws.send_json({
                    "type": "challenge_result",
                    "challenge_id": ch["id"],
                    "challenge_type": ch["type"],
                    "instruction": ch["instruction"],
                    "passed": True,
                    "confidence": 0.92,
                })
                result_for_host = host_ws.receive_json()
                assert result_for_host["type"] == "challenge_result"
                assert result_for_host["passed"] is True

        # Passive voice sample endpoint logs & scores speech
        vs_resp = client.post(
            "/api/meeting/voice-sample",
            json={"room_id": room_id, "audio_base64": wav_b64},
        )
        assert vs_resp.status_code == 200
        vs_data = vs_resp.json()
        assert vs_data["classification"] == "HUMAN"

        events_resp = client.get(f"/api/meeting/{room_id}/events")
        assert events_resp.status_code == 200
        assert events_resp.json()["count"] == 2
