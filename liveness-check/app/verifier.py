"""Authoritative server-side liveness verification, forensic analysis, and attempt logging."""

from __future__ import annotations

import base64
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from fastapi import HTTPException

from app import challenges as challenge_mgr
from app import db
from app.models import StepProof, StepResult, VerifyLivenessRequest, VerifyLivenessResponse
from app.speech_stt import transcribe_digits_audio
from app.voice_detector import analyze_voice_wav, decode_wav_bytes, match_spoken_digits

PASS_CONFIDENCE_THRESHOLD = 0.65
MIN_YAW_DEG = 18.0
MAX_ROLL_DEG = 28.0
MIN_BLINK_MS = 70.0
MAX_BLINK_MS = 650.0


def _utc_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _verify_turn_head(expected: dict[str, Any], proof: StepProof | None) -> tuple[StepResult, dict[str, Any]]:
    ch_id = expected["id"]
    if proof is None or not proof.passed:
        reason = (proof.metrics.get("timeout_reason") if proof else None) or "Head turn challenge not completed"
        return (
            StepResult(challenge_id=ch_id, type="turn_head", passed=False, score=0.0, reason=reason),
            {},
        )

    expected_dir = expected["params"].get("direction")
    peak_yaw_deg = proof.metrics.get("peak_yaw_deg")
    max_roll_deg = proof.metrics.get("max_roll_deg")
    hold_ms = proof.metrics.get("hold_ms")

    if peak_yaw_deg is not None:
        yaw_deg = float(peak_yaw_deg)
        roll_deg = float(max_roll_deg or 0.0)
        info = {
            "peak_yaw_deg": round(yaw_deg, 1),
            "max_roll_deg": round(roll_deg, 1),
            "hold_ms": int(hold_ms or 0),
        }
        if roll_deg > MAX_ROLL_DEG:
            return (
                StepResult(
                    challenge_id=ch_id,
                    type="turn_head",
                    passed=False,
                    score=0.2,
                    reason=f"Excessive head tilt/roll ({roll_deg:.1f}° > {MAX_ROLL_DEG:.0f}°)",
                ),
                info,
            )
        if expected_dir == "left" and yaw_deg >= MIN_YAW_DEG:
            strength = min(1.0, 0.78 + (yaw_deg - MIN_YAW_DEG) * 0.012)
            return StepResult(challenge_id=ch_id, type="turn_head", passed=True, score=round(strength, 4)), info
        if expected_dir == "right" and yaw_deg <= -MIN_YAW_DEG:
            strength = min(1.0, 0.78 + (abs(yaw_deg) - MIN_YAW_DEG) * 0.012)
            return StepResult(challenge_id=ch_id, type="turn_head", passed=True, score=round(strength, 4)), info

        return (
            StepResult(
                challenge_id=ch_id,
                type="turn_head",
                passed=False,
                score=0.2,
                reason=f"3D head yaw ({yaw_deg:.1f}°) did not reach {expected_dir} threshold (±{MIN_YAW_DEG:.0f}°)",
            ),
            info,
        )

    # Legacy 2D yaw_ratio fallback
    peak_yaw = proof.metrics.get("peak_yaw")
    if peak_yaw is None:
        return (
            StepResult(challenge_id=ch_id, type="turn_head", passed=False, score=0.2, reason="Missing head-yaw telemetry"),
            {},
        )

    yaw_val = float(peak_yaw)
    info = {"peak_yaw_ratio": round(yaw_val, 3)}
    if expected_dir == "left" and yaw_val > 0.62:
        strength = min(1.0, 0.75 + (yaw_val - 0.62) * 1.2)
        return StepResult(challenge_id=ch_id, type="turn_head", passed=True, score=round(strength, 4)), info
    if expected_dir == "right" and yaw_val < 0.38:
        strength = min(1.0, 0.75 + (0.38 - yaw_val) * 1.2)
        return StepResult(challenge_id=ch_id, type="turn_head", passed=True, score=round(strength, 4)), info

    return (
        StepResult(
            challenge_id=ch_id,
            type="turn_head",
            passed=False,
            score=0.2,
            reason=f"Head turn did not reach {expected_dir} threshold",
        ),
        info,
    )


def _verify_blink_twice(expected: dict[str, Any], proof: StepProof | None) -> tuple[StepResult, dict[str, Any]]:
    ch_id = expected["id"]
    required = int(expected["params"].get("required_blinks", 2))
    if proof is None or not proof.passed:
        reason = (proof.metrics.get("timeout_reason") if proof else None) or "Blink challenge not completed"
        return (
            StepResult(challenge_id=ch_id, type="blink_twice", passed=False, score=0.0, reason=reason),
            {},
        )

    blink_count = int(proof.metrics.get("blink_count", 0))
    durations = [float(d) for d in proof.metrics.get("blink_durations_ms", [])]
    min_ear = proof.metrics.get("min_ear")
    avg_dur = round(sum(durations) / len(durations), 1) if durations else None

    info = {
        "blink_count": blink_count,
        "avg_duration_ms": avg_dur,
        "min_ear": round(float(min_ear), 3) if min_ear is not None else None,
    }

    if blink_count < required:
        return (
            StepResult(
                challenge_id=ch_id,
                type="blink_twice",
                passed=False,
                score=round(min(0.5, blink_count / max(1, required) * 0.5), 4),
                reason=f"Detected {blink_count}/{required} blinks",
            ),
            info,
        )

    if durations:
        valid_durations = [d for d in durations if MIN_BLINK_MS <= d <= MAX_BLINK_MS]
        if len(valid_durations) < required:
            return (
                StepResult(
                    challenge_id=ch_id,
                    type="blink_twice",
                    passed=False,
                    score=0.3,
                    reason=f"Blink duration outside natural range ({MIN_BLINK_MS:.0f}-{MAX_BLINK_MS:.0f} ms)",
                ),
                info,
            )

    return StepResult(challenge_id=ch_id, type="blink_twice", passed=True, score=0.95), info


def _verify_read_digits(
    expected: dict[str, Any],
    proof: StepProof | None,
    audio_base64: str | None,
    transcript: str | None,
) -> tuple[StepResult, str | None, float | None, bool | None, float, float, dict[str, Any], dict[str, Any]]:
    """
    Validate spoken digits, lip-audio sync, and voice authenticity.
    Returns (StepResult, voice_class, voice_conf, digit_match, voice_score, digit_score, sync_info, voice_info).
    """
    ch_id = expected["id"]
    expected_digits = str(expected["params"].get("digits", ""))

    if proof is not None and not proof.passed and proof.metrics.get("timeout_reason"):
        return (
            StepResult(
                challenge_id=ch_id,
                type="read_digits",
                passed=False,
                score=0.0,
                reason=proof.metrics["timeout_reason"],
            ),
            None,
            None,
            False,
            0.0,
            0.0,
            {},
            {},
        )

    if not audio_base64:
        return (
            StepResult(
                challenge_id=ch_id,
                type="read_digits",
                passed=False,
                score=0.0,
                reason="Missing microphone audio for digit challenge",
            ),
            None,
            None,
            False,
            0.0,
            0.0,
            {},
            {},
        )

    try:
        wav_bytes = base64.b64decode(audio_base64, validate=True)
        voice_res = analyze_voice_wav(wav_bytes)
        y_audio, sr_audio = decode_wav_bytes(wav_bytes)
    except Exception as exc:
        return (
            StepResult(
                challenge_id=ch_id,
                type="read_digits",
                passed=False,
                score=0.0,
                reason=f"Invalid audio: {exc}",
            ),
            None,
            None,
            False,
            0.0,
            0.0,
            {},
            {},
        )

    voice_class = voice_res["classification"]
    voice_conf = float(voice_res["confidence"])
    voice_score = voice_conf if voice_class == "HUMAN" else max(0.0, 1.0 - voice_conf)
    feats = voice_res.get("features", {})
    voice_info = {
        "classification": voice_class,
        "confidence": voice_conf,
        "duration_sec": voice_res.get("duration_sec"),
        "f0_mean_hz": feats.get("f0_mean_hz", 0.0),
        "f0_cv": feats.get("f0_cv", 0.0),
        "pitch_jitter": feats.get("pitch_jitter", 0.0),
        "shimmer": feats.get("shimmer", 0.0),
        "mfcc_var": feats.get("mfcc_var", 0.0),
        "spectral_flatness": round(float(feats.get("spectral_flatness", 0.0)), 4),
        "spectral_flux": feats.get("spectral_flux", 0.0),
    }

    if voice_class != "HUMAN":
        return (
            StepResult(
                challenge_id=ch_id,
                type="read_digits",
                passed=False,
                score=round(voice_score * 0.4, 4),
                reason="AI-generated voice detected",
            ),
            voice_class,
            voice_conf,
            False,
            voice_score,
            0.0,
            {},
            voice_info,
        )

    metrics = proof.metrics if proof else {}
    mar_frames = int(metrics.get("mar_active_frames", 0))
    lip_audio_sync = metrics.get("lip_audio_sync")

    if lip_audio_sync is not None and float(lip_audio_sync) < 0.25:
        sync_info = {
            "digit_match": False,
            "digit_score": 0.0,
            "expected_digits": expected_digits,
            "heard_digits": "",
            "lip_audio_sync": round(float(lip_audio_sync), 3),
            "mar_active_frames": mar_frames,
        }
        return (
            StepResult(
                challenge_id=ch_id,
                type="read_digits",
                passed=False,
                score=0.25,
                reason=f"Lip movement did not sync with microphone audio ({float(lip_audio_sync):.2f})",
            ),
            voice_class,
            voice_conf,
            False,
            voice_score,
            0.0,
            sync_info,
            voice_info,
        )

    # Prefer authoritative server-side STT; fall back to client transcript only if server STT returned empty
    server_transcript = transcribe_digits_audio(y_audio, sr_audio)
    effective_transcript = server_transcript if server_transcript.strip() else (transcript or "").strip()

    digit_res = match_spoken_digits(expected_digits, effective_transcript)
    digit_match = bool(digit_res["matched"])
    digit_score = float(digit_res["score"])
    heard_digits = digit_res["normalized_transcript"]
    sync_info = {
        "digit_match": digit_match,
        "digit_score": digit_score,
        "expected_digits": expected_digits,
        "heard_digits": heard_digits,
        "heard_text": effective_transcript,
        "lip_audio_sync": round(float(lip_audio_sync), 3) if lip_audio_sync is not None else None,
        "mar_active_frames": mar_frames,
    }

    if not digit_match:
        heard_label = heard_digits or effective_transcript or "nothing recognized"
        return (
            StepResult(
                challenge_id=ch_id,
                type="read_digits",
                passed=False,
                score=round(0.4 * voice_score + 0.6 * digit_score, 4),
                reason=f"Spoken digits did not match (expected {expected_digits}, heard '{heard_label}')",
            ),
            voice_class,
            voice_conf,
            False,
            voice_score,
            digit_score,
            sync_info,
            voice_info,
        )

    combined_step = round(0.6 * voice_score + 0.4 * digit_score, 4)
    return (
        StepResult(challenge_id=ch_id, type="read_digits", passed=True, score=combined_step),
        voice_class,
        voice_conf,
        digit_match,
        voice_score,
        digit_score,
        sync_info,
        voice_info,
    )


def verify_liveness_session(
    payload: VerifyLivenessRequest,
    db_path: str | Path | None = None,
) -> VerifyLivenessResponse:
    """Validate session, score all challenge proofs, build forensic report, and log to SQLite."""
    ok, reason, session = challenge_mgr.validate_session_active(payload.session_id, db_path=db_path)
    if session is None:
        raise HTTPException(status_code=404, detail="Session not found")

    if not ok:
        if reason == "Session expired":
            db.mark_session_consumed(payload.session_id, db_path=db_path)
            failure_reason = "Session expired"
        else:
            failure_reason = "Replay detected: session already consumed"

        attempt_id = db.log_attempt(
            session_id=payload.session_id,
            created_at=_utc_iso(),
            challenges=session["challenges"],
            step_results=[],
            verdict="FAIL",
            confidence=0.0,
            failure_reason=failure_reason,
            db_path=db_path,
        )
        return VerifyLivenessResponse(
            attempt_id=attempt_id,
            session_id=payload.session_id,
            verdict="FAIL",
            confidence=0.0,
            step_results=[],
            failure_reason=failure_reason,
        )

    db.mark_session_consumed(payload.session_id, db_path=db_path)

    proof_by_id = {p.challenge_id: p for p in payload.step_proofs}
    step_results: list[StepResult] = []
    turn_score = 0.0
    blink_score = 0.0
    voice_score = 0.0
    digit_score = 0.0
    voice_class: str | None = None
    voice_conf: float | None = None
    digit_match: bool | None = None
    analysis: dict[str, Any] = {}

    for ch in session["challenges"]:
        proof = proof_by_id.get(ch["id"])
        if ch["type"] == "turn_head":
            res, head_info = _verify_turn_head(ch, proof)
            turn_score = res.score
            analysis["head_pose"] = head_info
            step_results.append(res)
        elif ch["type"] == "blink_twice":
            res, blink_info = _verify_blink_twice(ch, proof)
            blink_score = res.score
            analysis["blink_physics"] = blink_info
            step_results.append(res)
        elif ch["type"] == "read_digits":
            res, voice_class, voice_conf, digit_match, voice_score, digit_score, sync_info, voice_info = (
                _verify_read_digits(ch, proof, payload.audio_base64, payload.transcript)
            )
            analysis["speech_sync"] = sync_info
            analysis["voice_forensics"] = voice_info
            step_results.append(res)

    confidence = round(
        min(
            1.0,
            max(
                0.0,
                0.30 * turn_score + 0.30 * blink_score + 0.25 * voice_score + 0.15 * digit_score,
            ),
        ),
        4,
    )

    failed_reasons = [r.reason for r in step_results if not r.passed and r.reason]
    all_passed = len(step_results) == len(session["challenges"]) and all(r.passed for r in step_results)
    if all_passed and voice_class == "HUMAN" and confidence >= PASS_CONFIDENCE_THRESHOLD:
        verdict = "PASS"
        failure_reason = None
    else:
        verdict = "FAIL"
        if failed_reasons:
            failure_reason = "; ".join(failed_reasons)
        elif confidence < PASS_CONFIDENCE_THRESHOLD:
            failure_reason = f"Confidence {confidence:.2f} below threshold {PASS_CONFIDENCE_THRESHOLD:.2f}"
        else:
            failure_reason = "Verification failed"

    attempt_id = db.log_attempt(
        session_id=payload.session_id,
        created_at=_utc_iso(),
        challenges=session["challenges"],
        step_results=[r.model_dump() for r in step_results],
        verdict=verdict,
        confidence=confidence,
        voice_classification=voice_class,
        voice_confidence=voice_conf,
        failure_reason=failure_reason,
        db_path=db_path,
    )

    return VerifyLivenessResponse(
        attempt_id=attempt_id,
        session_id=payload.session_id,
        verdict=verdict,
        confidence=confidence,
        step_results=step_results,
        voice_classification=voice_class,
        voice_confidence=voice_conf,
        digit_match=digit_match,
        failure_reason=failure_reason,
        analysis=analysis,
    )
