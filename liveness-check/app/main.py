"""FastAPI application for Webcam Liveness Check & Attempt Logging."""

from __future__ import annotations

import base64
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Literal

from fastapi import FastAPI, HTTPException, Query, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from app import db
from app.challenges import create_challenge_session
from app.meetings import generate_meeting_challenge, room_manager
from app.models import (
    AttemptListResponse,
    AttemptRecord,
    CreateMeetingResponse,
    MeetingEventListResponse,
    MeetingEventRecord,
    StartChallengeResponse,
    VerifyLivenessRequest,
    VerifyLivenessResponse,
    VoiceAnalysisRequest,
    VoiceAnalysisResponse,
    VoiceSampleRequest,
    VoiceSampleResponse,
)
from app.verifier import verify_liveness_session
from app.voice_detector import analyze_voice_wav, match_spoken_digits

STATIC_DIR = Path(__file__).resolve().parent.parent / "static"
STATIC_DIR.mkdir(parents=True, exist_ok=True)


@asynccontextmanager
async def lifespan(_: FastAPI):
    """Ensure SQLite tables exist on application startup."""
    db.init_db()
    yield


app = FastAPI(
    title="Webcam Liveness Check API",
    description="Randomized challenge-response liveness verification with voice anti-spoofing and attempt logging.",
    version="0.1.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


@app.get("/", include_in_schema=False)
async def serve_index() -> FileResponse:
    """Serve the Verid Showcase Homepage."""
    return FileResponse(STATIC_DIR / "index.html")


@app.get("/live-check", include_in_schema=False)
async def serve_live_check() -> FileResponse:
    """Serve the Self-Service Live Liveness Check app."""
    return FileResponse(STATIC_DIR / "live-check.html")


@app.get("/meeting", include_in_schema=False)
async def serve_meeting() -> FileResponse:
    """Serve the Host-Monitored Live Meeting app."""
    return FileResponse(STATIC_DIR / "meeting.html")


@app.get("/health")
async def health_check() -> dict[str, str]:
    """Service health check."""
    return {
        "status": "healthy",
        "timestamp": datetime.now(timezone.utc).isoformat(),
    }


@app.post("/api/liveness/start", response_model=StartChallengeResponse)
async def start_liveness_session() -> StartChallengeResponse:
    """Issue a new timed, randomized 3-step liveness challenge session."""
    return create_challenge_session()


@app.post("/api/liveness/analyze-voice", response_model=VoiceAnalysisResponse)
async def analyze_voice_endpoint(payload: VoiceAnalysisRequest) -> VoiceAnalysisResponse:
    """Analyze Base64 PCM WAV audio for AI voice spoofing and match spoken digits."""
    try:
        wav_bytes = base64.b64decode(payload.audio_base64, validate=True)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"Invalid base64 audio: {exc}") from exc

    try:
        voice_res = analyze_voice_wav(wav_bytes)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    digit_res = match_spoken_digits(payload.expected_digits, payload.transcript)
    return VoiceAnalysisResponse(
        voice_classification=voice_res["classification"],
        voice_confidence=voice_res["confidence"],
        duration_sec=voice_res["duration_sec"],
        rms=voice_res["rms"],
        digit_match=digit_res["matched"],
        digit_score=digit_res["score"],
        normalized_transcript=digit_res["normalized_transcript"],
    )


@app.post("/api/liveness/verify", response_model=VerifyLivenessResponse)
async def verify_liveness_endpoint(payload: VerifyLivenessRequest) -> VerifyLivenessResponse:
    """Verify all completed liveness challenges, score confidence, and log the attempt."""
    return verify_liveness_session(payload)


@app.get("/api/attempts", response_model=AttemptListResponse)
async def get_attempts(
    limit: int = Query(default=50, ge=1, le=200),
    verdict: Literal["PASS", "FAIL"] | None = Query(default=None),
) -> AttemptListResponse:
    """Return recent liveness verification attempts from the SQLite attempt log."""
    rows = db.list_attempts(limit=limit, verdict=verdict)
    attempts = [AttemptRecord(**row) for row in rows]
    return AttemptListResponse(count=len(attempts), attempts=attempts)


@app.delete("/api/attempts")
async def clear_attempts_endpoint() -> dict[str, int | str]:
    """Clear all logged attempts from the SQLite attempt log."""
    deleted = db.clear_attempts()
    return {"status": "cleared", "deleted": deleted}


@app.post("/api/meeting/create", response_model=CreateMeetingResponse)
async def create_meeting_room() -> CreateMeetingResponse:
    """Create a new Host-Monitored Live Meeting room and return invite URLs."""
    room_id = room_manager.create_room()
    return CreateMeetingResponse(
        room_id=room_id,
        host_url=f"/meeting?room={room_id}&role=host",
        guest_url=f"/meeting?room={room_id}&role=guest",
    )


@app.get("/api/meeting/{room_id}/events", response_model=MeetingEventListResponse)
async def get_meeting_events(
    room_id: str,
    limit: int = Query(default=50, ge=1, le=200),
) -> MeetingEventListResponse:
    """Return logged challenges and passive voice samples for a meeting room."""
    rows = db.list_meeting_events(room_id=room_id, limit=limit)
    events = [MeetingEventRecord(**row) for row in rows]
    return MeetingEventListResponse(count=len(events), events=events)


@app.post("/api/meeting/voice-sample", response_model=VoiceSampleResponse)
async def analyze_meeting_voice_sample(payload: VoiceSampleRequest) -> VoiceSampleResponse:
    """Analyze a passive or challenged speech WAV snippet from a meeting guest."""
    try:
        wav_bytes = base64.b64decode(payload.audio_base64, validate=True)
        res = analyze_voice_wav(wav_bytes)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"Invalid audio sample: {exc}") from exc

    now_iso = datetime.now(timezone.utc).isoformat()
    db.log_meeting_event(
        room_id=payload.room_id,
        created_at=now_iso,
        event_type="voice_sample",
        prompt="Passive speech sample",
        verdict=res["classification"],
        confidence=res["confidence"],
        details={"duration_sec": res["duration_sec"], "rms": res["rms"]},
    )

    await room_manager.broadcast_room(
        payload.room_id,
        {
            "type": "voice_sample_result",
            "room_id": payload.room_id,
            "created_at": now_iso,
            "classification": res["classification"],
            "confidence": res["confidence"],
            "duration_sec": res["duration_sec"],
        },
    )

    return VoiceSampleResponse(
        room_id=payload.room_id,
        classification=res["classification"],
        confidence=res["confidence"],
        duration_sec=res["duration_sec"],
    )


@app.websocket("/ws/meeting/{room_id}/{role}")
async def meeting_websocket(websocket: WebSocket, room_id: str, role: str) -> None:
    """WebSocket hub for WebRTC signaling, timed challenge dispatch, and live trust events."""
    if role not in {"host", "guest"}:
        await websocket.close(code=1008)
        return

    await room_manager.connect(room_id, role, websocket)
    try:
        while True:
            msg = await websocket.receive_json()
            msg_type = msg.get("type")

            if msg_type in {"offer", "answer", "ice-candidate"}:
                await room_manager.relay_to_peer(room_id, role, msg)
            elif msg_type == "trigger_challenge" and role == "host":
                challenge = generate_meeting_challenge(
                    category=msg.get("category"),
                    custom_prompt=msg.get("custom_prompt"),
                    ttl_seconds=int(msg.get("ttl_seconds", 15)),
                )
                await room_manager.broadcast_room(
                    room_id,
                    {"type": "challenge_issued", "challenge": challenge},
                )
            elif msg_type == "challenge_result" and role == "guest":
                now_iso = datetime.now(timezone.utc).isoformat()
                verdict = "PASS" if msg.get("passed") else "FAIL"
                confidence = float(msg.get("confidence", 0.9 if msg.get("passed") else 0.0))
                instruction = str(msg.get("instruction", msg.get("challenge_type", "Challenge")))
                db.log_meeting_event(
                    room_id=room_id,
                    created_at=now_iso,
                    event_type="challenge",
                    prompt=instruction,
                    verdict=verdict,
                    confidence=confidence,
                    details={
                        "challenge_id": msg.get("challenge_id"),
                        "challenge_type": msg.get("challenge_type"),
                        "reason": msg.get("reason"),
                    },
                )
                await room_manager.send_to_role(
                    room_id,
                    "host",
                    {
                        "type": "challenge_result",
                        "created_at": now_iso,
                        "challenge_id": msg.get("challenge_id"),
                        "challenge_type": msg.get("challenge_type"),
                        "instruction": instruction,
                        "passed": bool(msg.get("passed")),
                        "confidence": confidence,
                        "reason": msg.get("reason"),
                    },
                )
    except WebSocketDisconnect:
        await room_manager.disconnect(room_id, role)
