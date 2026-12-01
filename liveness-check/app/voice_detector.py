"""Deterministic WAV voice anti-spoofing, acoustic forensics, and spoken digit matcher."""

from __future__ import annotations

import io
import re
import wave
from difflib import SequenceMatcher
from typing import Any

import numpy as np
from scipy.fft import dct, fft

MIN_DURATION_SEC = 0.4
MIN_RMS_ENERGY = 0.003

_WORD_TO_DIGIT = {
    "zero": "0",
    "oh": "0",
    "o": "0",
    "one": "1",
    "won": "1",
    "two": "2",
    "too": "2",
    "to": "2",
    "three": "3",
    "four": "4",
    "for": "4",
    "five": "5",
    "six": "6",
    "seven": "7",
    "eight": "8",
    "ate": "8",
    "nine": "9",
}


def decode_wav_bytes(wav_bytes: bytes, target_sr: int = 16000) -> tuple[np.ndarray, int]:
    """Decode 16-bit PCM WAV bytes into a mono float32 array at target_sr."""
    if not wav_bytes or len(wav_bytes) < 44:
        raise ValueError("WAV audio is empty or too short")

    try:
        with wave.open(io.BytesIO(wav_bytes), "rb") as wf:
            channels = wf.getnchannels()
            sample_width = wf.getsampwidth()
            sr = wf.getframerate()
            n_frames = wf.getnframes()
            raw = wf.readframes(n_frames)
    except wave.Error as exc:
        raise ValueError(f"Invalid WAV audio: {exc}") from exc

    if sample_width != 2:
        raise ValueError(f"Unsupported WAV sample width: {sample_width * 8}-bit (expected 16-bit PCM)")
    if sr <= 0 or n_frames <= 0:
        raise ValueError("WAV audio contains no frames")

    samples = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
    if channels > 1:
        samples = samples.reshape(-1, channels).mean(axis=1)

    duration_sec = len(samples) / float(sr)
    if duration_sec < MIN_DURATION_SEC:
        raise ValueError(f"Audio too short ({duration_sec:.2f}s < {MIN_DURATION_SEC:.2f}s)")

    if sr != target_sr:
        new_length = max(1, int(round(len(samples) * (target_sr / float(sr)))))
        samples = np.interp(
            np.linspace(0, len(samples) - 1, new_length),
            np.arange(len(samples)),
            samples,
        ).astype(np.float32)
        sr = target_sr

    rms = float(np.sqrt(np.mean(samples ** 2)))
    if rms < MIN_RMS_ENERGY:
        raise ValueError("Audio appears silent; please speak clearly into the microphone")

    return samples, sr


def _mel_filterbank(sr: int, n_fft: int, n_mels: int = 26) -> np.ndarray:
    """Build a triangular Mel filterbank matrix of shape (n_mels, n_fft // 2)."""
    low_mel = 0.0
    high_mel = 2595.0 * np.log10(1.0 + (sr / 2.0) / 700.0)
    mel_points = np.linspace(low_mel, high_mel, n_mels + 2)
    hz_points = 700.0 * (10.0 ** (mel_points / 2595.0) - 1.0)
    bins = np.floor((n_fft + 1) * hz_points / sr).astype(int)
    n_spec = n_fft // 2
    fbank = np.zeros((n_mels, n_spec), dtype=np.float32)

    for m in range(1, n_mels + 1):
        f_left, f_center, f_right = bins[m - 1], bins[m], bins[m + 1]
        for k in range(max(0, f_left), min(n_spec, f_center)):
            if f_center > f_left:
                fbank[m - 1, k] = (k - f_left) / float(f_center - f_left)
        for k in range(max(0, f_center), min(n_spec, f_right)):
            if f_right > f_center:
                fbank[m - 1, k] = (f_right - k) / float(f_right - f_center)
    return fbank


def compute_mfcc_and_flux(y: np.ndarray, sr: int) -> tuple[float, float]:
    """Compute Mel-frequency cepstral variance and mean spectral flux."""
    win_len = min(len(y), max(128, int(0.025 * sr)))  # 25 ms
    hop_len = max(64, int(0.010 * sr))  # 10 ms
    n_fft = 512
    window = np.hanning(win_len).astype(np.float32)
    fbank = _mel_filterbank(sr, n_fft, n_mels=26)

    spectra: list[np.ndarray] = []
    mfccs: list[np.ndarray] = []
    for start in range(0, len(y) - win_len + 1, hop_len):
        frame = y[start : start + win_len] * window
        if float(np.sqrt(np.mean(frame ** 2))) < 0.005:
            continue
        mag = np.abs(fft(frame, n=n_fft))[: n_fft // 2]
        power = (mag ** 2) / n_fft
        spectra.append(mag)
        mel_energy = np.maximum(1e-10, np.dot(fbank, power))
        coeff = dct(np.log(mel_energy), type=2, norm="ortho")[:13]
        mfccs.append(coeff)

    if len(mfccs) < 2:
        return 0.0, 0.0

    mfcc_mat = np.vstack(mfccs)
    mfcc_var = float(np.mean(np.var(mfcc_mat, axis=0)))

    flux_vals = [
        float(np.linalg.norm(spectra[i] - spectra[i - 1]) / (np.linalg.norm(spectra[i - 1]) + 1e-8))
        for i in range(1, len(spectra))
    ]
    spectral_flux = float(np.mean(flux_vals)) if flux_vals else 0.0
    return mfcc_var, spectral_flux


def compute_pitch_and_shimmer(y: np.ndarray, sr: int) -> dict[str, float]:
    """Estimate F0 pitch contour, pitch CV, jitter, and amplitude shimmer via autocorrelation."""
    frame_len = max(256, int(0.030 * sr))  # 30 ms
    hop_len = max(128, int(0.015 * sr))   # 15 ms
    min_lag = max(1, int(sr / 350.0))
    max_lag = min(frame_len - 1, int(sr / 70.0))

    f0_list: list[float] = []
    peaks: list[float] = []

    for start in range(0, len(y) - frame_len + 1, hop_len):
        frame = y[start : start + frame_len]
        rms = float(np.sqrt(np.mean(frame ** 2)))
        if rms < 0.01:
            continue
        centered = frame - np.mean(frame)
        acf = np.correlate(centered, centered, mode="full")[frame_len - 1 :]
        if acf[0] <= 1e-8 or max_lag <= min_lag:
            continue
        segment = acf[min_lag:max_lag]
        best_idx = int(np.argmax(segment))
        strength = float(segment[best_idx] / acf[0])
        if strength > 0.25:
            lag = min_lag + best_idx
            f0_list.append(sr / float(lag))
            peaks.append(float(np.max(np.abs(frame))))

    if len(f0_list) < 3:
        return {"f0_mean_hz": 0.0, "f0_cv": 0.0, "pitch_jitter": 0.0, "shimmer": 0.0}

    f0_arr = np.array(f0_list, dtype=np.float32)
    f0_mean = float(np.mean(f0_arr))
    f0_cv = float(np.std(f0_arr) / (f0_mean + 1e-8))
    periods = 1.0 / f0_arr
    jitter = float(np.mean(np.abs(np.diff(periods))) / (np.mean(periods) + 1e-8))

    pk_arr = np.array(peaks, dtype=np.float32)
    shimmer = float(np.mean(np.abs(np.diff(pk_arr))) / (np.mean(pk_arr) + 1e-8))

    return {
        "f0_mean_hz": round(f0_mean, 2),
        "f0_cv": round(f0_cv, 4),
        "pitch_jitter": round(jitter, 4),
        "shimmer": round(shimmer, 4),
    }


def extract_acoustic_features(y: np.ndarray, sr: int) -> dict[str, float]:
    """Extract deterministic time-domain, spectral, and forensic acoustic features."""
    features: dict[str, float] = {
        "mean": float(np.mean(y)),
        "std": float(np.std(y)),
        "max": float(np.max(np.abs(y))),
        "rms": float(np.sqrt(np.mean(y ** 2))),
    }

    zero_crossings = np.sum(np.abs(np.diff(np.sign(y)))) / 2.0
    features["zcr"] = float(zero_crossings / max(1, len(y)))

    segment = y[: min(len(y), sr * 3)]
    frame_size = max(1, sr // 10)  # 100 ms frames
    n_frames = len(segment) // frame_size
    n_fft = min(2048, frame_size)

    if n_frames > 0 and n_fft >= 64:
        frame_energies = np.array(
            [
                float(np.mean(segment[i * frame_size : (i + 1) * frame_size] ** 2))
                for i in range(n_frames)
            ]
        )
        active_thresh = max(1e-8, float(np.max(frame_energies)) * 0.1)
        spectra = [
            np.abs(fft(segment[i * frame_size : i * frame_size + n_fft], n=n_fft))[: n_fft // 2]
            for i in range(n_frames)
            if frame_energies[i] >= active_thresh
        ]
        spectrum = np.mean(spectra, axis=0) if spectra else np.abs(fft(segment[:n_fft], n=n_fft))[: n_fft // 2]
    else:
        n_fft = min(2048, len(segment))
        spectrum = np.abs(fft(segment, n=n_fft))[: n_fft // 2]

    freqs = np.fft.fftfreq(n_fft, 1.0 / sr)[: n_fft // 2]

    spec_sum = float(np.sum(spectrum))
    if spec_sum > 0:
        features["spectral_centroid"] = float(np.sum(freqs * spectrum) / spec_sum)
        cumsum = np.cumsum(spectrum)
        rolloff_idx = int(np.searchsorted(cumsum, 0.85 * cumsum[-1]))
        features["spectral_rolloff"] = float(freqs[min(rolloff_idx, len(freqs) - 1)])
    else:
        features["spectral_centroid"] = 0.0
        features["spectral_rolloff"] = 0.0

    positive = spectrum[spectrum > 0]
    if len(positive) > 0:
        geo_mean = float(np.exp(np.mean(np.log(positive + 1e-10))))
        arith_mean = float(np.mean(positive))
        features["spectral_flatness"] = float(geo_mean / (arith_mean + 1e-10))
    else:
        features["spectral_flatness"] = 0.0

    if n_frames > 1:
        energies = [
            float(np.sum(segment[i * frame_size : (i + 1) * frame_size] ** 2))
            for i in range(n_frames)
        ]
        features["energy_variance"] = float(np.var(energies) / (np.mean(energies) + 1e-10))
    else:
        features["energy_variance"] = 0.0

    mfcc_var, spectral_flux = compute_mfcc_and_flux(segment, sr)
    features["mfcc_var"] = round(mfcc_var, 4)
    features["spectral_flux"] = round(spectral_flux, 4)
    features.update(compute_pitch_and_shimmer(segment, sr))
    return features


def classify_acoustic_features(features: dict[str, float]) -> tuple[str, float]:
    """Deterministically score extracted forensic features into HUMAN vs AI_GENERATED."""
    ai_score = 0.0
    total_weight = 0.0

    flatness = features.get("spectral_flatness", 0.0)
    if flatness > 0.30:
        ai_score += 0.22
    elif flatness > 0.15:
        ai_score += 0.10
    total_weight += 0.22

    energy_var = features.get("energy_variance", 1.0)
    if energy_var < 0.05:
        ai_score += 0.20
    elif energy_var < 0.15:
        ai_score += 0.10
    total_weight += 0.20

    # Natural speech exhibits micro-jitter, shimmer, and MFCC dynamics
    jitter = features.get("pitch_jitter", 0.02)
    if jitter > 0 and jitter < 0.005:
        ai_score += 0.15
    total_weight += 0.15

    shimmer = features.get("shimmer", 0.05)
    if shimmer > 0 and shimmer < 0.02:
        ai_score += 0.13
    total_weight += 0.13

    mfcc_var = features.get("mfcc_var", 10.0)
    if mfcc_var < 2.0:
        ai_score += 0.15
    total_weight += 0.15

    rms = features.get("rms", 0.0)
    peak = features.get("max", 0.0)
    crest_factor = (peak / rms) if rms > 1e-8 else 0.0
    if rms > 0.01 and crest_factor < 2.5:
        ai_score += 0.15
    total_weight += 0.15

    prob_ai = max(0.0, min(1.0, ai_score / total_weight))
    if prob_ai >= 0.50:
        return "AI_GENERATED", round(prob_ai, 4)
    return "HUMAN", round(1.0 - prob_ai, 4)


def analyze_voice_wav(wav_bytes: bytes) -> dict[str, Any]:
    """Decode WAV bytes, extract forensic features, and return deterministic classification."""
    y, sr = decode_wav_bytes(wav_bytes)
    features = extract_acoustic_features(y, sr)
    classification, confidence = classify_acoustic_features(features)
    return {
        "classification": classification,
        "confidence": confidence,
        "duration_sec": round(len(y) / float(sr), 3),
        "rms": round(features["rms"], 4),
        "features": features,
    }


def normalize_spoken_digits(transcript: str | None) -> str:
    """Extract and normalize spoken digits (words or numerals) from a transcript."""
    if not transcript:
        return ""
    tokens = re.findall(r"[a-zA-Z]+|\d", transcript.lower())
    digits: list[str] = []
    for token in tokens:
        if token.isdigit():
            digits.append(token)
        elif token in _WORD_TO_DIGIT:
            digits.append(_WORD_TO_DIGIT[token])
    return "".join(digits)


def match_spoken_digits(expected_digits: str, transcript: str | None) -> dict[str, Any]:
    """Compare normalized spoken digits against the expected challenge digits."""
    expected = re.sub(r"\D", "", expected_digits or "")
    normalized = normalize_spoken_digits(transcript)

    if not expected:
        return {"matched": False, "score": 0.0, "normalized_transcript": normalized}
    if not normalized:
        return {"matched": False, "score": 0.0, "normalized_transcript": ""}

    if expected in normalized:
        return {"matched": True, "score": 1.0, "normalized_transcript": normalized}

    if len(normalized) < max(3, len(expected) - 1):
        return {"matched": False, "score": round(len(normalized) / max(1, len(expected)) * 0.5, 4), "normalized_transcript": normalized}

    similarity = SequenceMatcher(None, expected, normalized).ratio()
    return {
        "matched": similarity >= 0.75,
        "score": round(float(similarity), 4),
        "normalized_transcript": normalized,
    }
