"""Pydantic v2 models for the Liveness Check API."""

from __future__ import annotations

from typing import Any, Literal
from pydantic import BaseModel, Field


ChallengeType = Literal["turn_head", "blink_twice", "read_digits"]
VerdictType = Literal["PASS", "FAIL"]


class ChallengeItem(BaseModel):
    """A single randomized liveness challenge step."""

    id: str
    type: ChallengeType
    instruction: str
    ttl_seconds: int = 10
    params: dict[str, Any] = Field(default_factory=dict)


class StartChallengeResponse(BaseModel):
    """Response returned when starting a new liveness check session."""

    session_id: str
    expires_at: str
    ttl_seconds: int
    challenges: list[ChallengeItem]


class AttemptRecord(BaseModel):
    """A persisted liveness verification attempt."""

    id: int
    session_id: str
    created_at: str
    challenges: list[dict[str, Any]]
    step_results: list[dict[str, Any]]
    verdict: VerdictType
    confidence: float = Field(..., ge=0.0, le=1.0)
    voice_classification: str | None = None
    voice_confidence: float | None = None
    failure_reason: str | None = None


class AttemptListResponse(BaseModel):
    """Response listing recent liveness verification attempts."""

    count: int
    attempts: list[AttemptRecord]


class VoiceAnalysisRequest(BaseModel):
    """Request payload for Phase 3 WAV voice anti-spoof & digit check."""

    audio_base64: str = Field(..., min_length=60)
    expected_digits: str = Field(..., min_length=4, max_length=8)
    transcript: str | None = None


class VoiceAnalysisResponse(BaseModel):
    """Response from deterministic WAV voice anti-spoof & digit matching."""

    voice_classification: Literal["HUMAN", "AI_GENERATED"]
    voice_confidence: float = Field(..., ge=0.0, le=1.0)
    duration_sec: float
    rms: float
    digit_match: bool
    digit_score: float = Field(..., ge=0.0, le=1.0)
    normalized_transcript: str


class StepProof(BaseModel):
    """Client-submitted proof for a single completed or attempted challenge."""

    challenge_id: str
    type: ChallengeType
    passed: bool = False
    metrics: dict[str, Any] = Field(default_factory=dict)
    snapshot_base64: str | None = None


class VerifyLivenessRequest(BaseModel):
    """Full session verification payload submitted at the end of a liveness check."""

    session_id: str
    step_proofs: list[StepProof] = Field(default_factory=list)
    audio_base64: str | None = None
    transcript: str | None = None


class StepResult(BaseModel):
    """Server-verified outcome for a single challenge step."""

    challenge_id: str
    type: ChallengeType
    passed: bool
    score: float = Field(..., ge=0.0, le=1.0)
    reason: str | None = None


class VerifyLivenessResponse(BaseModel):
    """Authoritative backend verdict and confidence breakdown."""

    attempt_id: int
    session_id: str
    verdict: VerdictType
    confidence: float = Field(..., ge=0.0, le=1.0)
    step_results: list[StepResult]
    voice_classification: str | None = None
    voice_confidence: float | None = None
    digit_match: bool | None = None
    failure_reason: str | None = None
    analysis: dict[str, Any] = Field(default_factory=dict)


class CreateMeetingResponse(BaseModel):
    """Response when creating a new Host-Monitored Live Meeting room."""

    room_id: str
    host_url: str
    guest_url: str


class VoiceSampleRequest(BaseModel):
    """Passive or challenged speech WAV sample from a live meeting guest."""

    room_id: str = Field(..., min_length=3, max_length=64)
    audio_base64: str = Field(..., min_length=60)


class VoiceSampleResponse(BaseModel):
    """Acoustic anti-spoofing verdict for a meeting voice sample."""

    room_id: str
    classification: Literal["HUMAN", "AI_GENERATED"]
    confidence: float = Field(..., ge=0.0, le=1.0)
    duration_sec: float


class MeetingEventRecord(BaseModel):
    """A logged challenge or passive voice-sample event in a meeting room."""

    id: int
    room_id: str
    created_at: str
    event_type: Literal["challenge", "voice_sample"]
    prompt: str
    verdict: str
    confidence: float | None = None
    details: dict[str, Any] = Field(default_factory=dict)


class MeetingEventListResponse(BaseModel):
    """List of logged events for a meeting room."""

    count: int
    events: list[MeetingEventRecord]


