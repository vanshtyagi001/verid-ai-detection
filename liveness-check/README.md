# Verid — Verify what's real.

Multimodal Human Liveness & Identity Verification with randomized anti-replay challenges, spoken-digit voice anti-spoofing, confidence scoring, and a persistent SQLite attempt log.

## Features

- **Randomized Anti-Replay Challenges:** Each session issues a shuffled 3-step sequence with a 60-second TTL (`turn_head` left/right, `blink_twice`, and `read_digits` with a random 4-digit code).
- **Real-Time Webcam Tracking:** Browser-side MediaPipe Face Landmarker (`@mediapipe/tasks-vision`) enforces single-face presence, head-yaw hold detection, Eye Aspect Ratio (EAR) blink state machine (`OPEN -> CLOSED -> OPEN` x2), and Mouth Aspect Ratio (MAR) lip activity.
- **Voice Anti-Spoofing & Digit Check:** Captures 16-bit mono PCM `.wav` microphone audio via Web Audio API + Web Speech API transcript, verified deterministically on the backend using `wave`, `numpy`, and `scipy` (adapted from `../voice-detection`).
- **Pass/Fail with Confidence:** Weighted server-side verdict (`0.30 * turn_head + 0.30 * blink_twice + 0.25 * voice_authenticity + 0.15 * digit_or_lip_score`, pass threshold `0.65`).
- **Attempt Log:** Persists every attempt (including blocked replays and expired sessions) in SQLite (`data/liveness.db`) with `All / PASS / FAIL` filtering in the UI.

## Quick Start

```powershell
cd d:\CSe\06-Hackathons\bits-n-byte\liveness-check
pip install -r requirements.txt
python -m uvicorn app.main:app --reload --port 8000
```

Open `http://localhost:8000` in Chrome or Edge and grant camera + microphone permissions.

## API Endpoints

| Method | Path | Description |
| :--- | :--- | :--- |
| `GET` | `/health` | Service health check |
| `POST` | `/api/liveness/start` | Issue a timed, randomized 3-step challenge session |
| `POST` | `/api/liveness/analyze-voice` | Standalone WAV voice anti-spoof & digit match check |
| `POST` | `/api/liveness/verify` | Authoritative session verification, scoring, and SQLite logging |
| `GET` | `/api/attempts` | List recent logged attempts (`?limit=50&verdict=PASS\|FAIL`) |

## Running Tests

```powershell
cd d:\CSe\06-Hackathons\bits-n-byte\liveness-check
python -m pytest -v
```
