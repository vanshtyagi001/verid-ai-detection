# Verid

**Verify what's real.** Multimodal human liveness and identity verification for high-trust calls and transactions.

## Overview

Verid prevents video-replay attacks, photo spoofing, and AI-cloned speech using randomized, time-bounded challenges verified across visual, gesture, and acoustic signals:

- **Self-Service Live Check (`/live-check`):** Issues a single-use, randomized 3-step challenge sequence with per-task timers (`10s` head turn, `10s` blink twice, `15s` read digits). Enforces 3D head-pose yaw/roll bounds, dual-signal blink duration physics (`70–650 ms`), lip-to-audio temporal sync, offline speech-to-text digit matching (`faster-whisper` `tiny.en`), and acoustic anti-spoofing, logging every verdict to SQLite.
- **Host-Monitored Live Meetings (`/meeting`):** 1-on-1 WebRTC video calls coordinated over FastAPI WebSockets. The host (or auto-random scheduler) dispatches timed facial, finger-count (`1–5`), or spoken prompts to the guest while a background sampler periodically analyzes speech snippets for synthetic voice characteristics.
- **Showcase (`/`)**: Interactive overview of both verification workflows.

## Repository Structure

```text
.
├── liveness-check/        # Main Verid application (FastAPI, MediaPipe, Three.js, SQLite)
│   ├── app/               # API routes, WebSocket hub, verifier, acoustic & STT engines
│   ├── static/            # Editorial frontend (index, live-check, meeting, 3D & landmark modules)
│   ├── tests/             # Automated pytest suite (20 tests)
│   └── requirements.txt
└── voice-detection/       # Earlier standalone AI voice detection REST API (reference)
```

## Local Setup

Requires Python 3.11+ (tested on Python 3.14.6) and a modern Chromium-based browser (Chrome or Edge) for webcam, microphone, and WebRTC access.

```powershell
cd liveness-check
pip install -r requirements.txt
python -m uvicorn app.main:app --reload --port 8000
```

Open `http://localhost:8000` in your browser:
- `/` — Platform showcase
- `/live-check` — Self-service verification and attempt log
- `/meeting` — Host-monitored 1-on-1 video call room

## API Endpoints

| Method | Path | Purpose |
| :--- | :--- | :--- |
| `GET` | `/health` | Service health check |
| `POST` | `/api/liveness/start` | Issue a randomized, timed 3-step liveness session |
| `POST` | `/api/liveness/analyze-voice` | Analyze 16-bit PCM WAV audio and spoken digits |
| `POST` | `/api/liveness/verify` | Authoritative session verification, forensic breakdown, and logging |
| `GET` | `/api/attempts` | Query logged verification attempts (`?limit=50&verdict=PASS\|FAIL`) |
| `DELETE` | `/api/attempts` | Clear logged attempts |
| `POST` | `/api/meeting/create` | Create a live meeting room and host/guest invite URLs |
| `POST` | `/api/meeting/voice-sample` | Score a passive speech WAV snippet during a live call |
| `GET` | `/api/meeting/{room_id}/events` | Fetch logged challenges and voice samples for a room |
| `WS` | `/ws/meeting/{room_id}/{role}` | WebRTC signaling and real-time challenge relay (`host` / `guest`) |

## Running Tests

```powershell
cd liveness-check
python -m pytest -v
```
