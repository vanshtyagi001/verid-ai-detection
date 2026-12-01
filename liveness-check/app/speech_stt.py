"""Offline server-side Speech-to-Text using faster-whisper (tiny.en INT8)."""

from __future__ import annotations

import logging
import threading

import numpy as np

logger = logging.getLogger(__name__)

_MODEL_LOCK = threading.Lock()
_MODEL = None


def _get_model():
    global _MODEL
    if _MODEL is not None:
        return _MODEL
    with _MODEL_LOCK:
        if _MODEL is None:
            from faster_whisper import WhisperModel

            _MODEL = WhisperModel("tiny.en", device="cpu", compute_type="int8")
    return _MODEL


def transcribe_digits_audio(y: np.ndarray, sr: int = 16000) -> str:
    """
    Transcribe a 16 kHz mono float32 audio array using tiny.en primed for digits.
    Returns empty string if transcription fails or produces no text.
    """
    if y is None or len(y) == 0:
        return ""
    if sr != 16000:
        new_len = max(1, int(round(len(y) * (16000.0 / float(sr)))))
        y = np.interp(np.linspace(0, len(y) - 1, new_len), np.arange(len(y)), y).astype(np.float32)

    try:
        model = _get_model()
        segments, _ = model.transcribe(
            y.astype(np.float32),
            language="en",
            beam_size=1,
            vad_filter=False,
            initial_prompt="Zero one two three four five six seven eight nine.",
        )
        return " ".join(seg.text.strip() for seg in segments if seg.text).strip()
    except Exception as exc:
        logger.warning("Server-side STT failed: %s", exc)
        return ""
