"""Live meeting room management, WebRTC signaling relay, and timed challenge generation."""

from __future__ import annotations

import secrets
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

from fastapi import WebSocket

DEFAULT_MEETING_CHALLENGE_TTL = 15

_SAMPLE_PHRASES = [
    "verify my live presence",
    "confirm this call is real",
    "human check in progress",
]


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def generate_meeting_challenge(
    category: str | None = None,
    custom_prompt: str | None = None,
    ttl_seconds: int = DEFAULT_MEETING_CHALLENGE_TTL,
) -> dict[str, Any]:
    """Generate a randomized or host-specified timed challenge for a meeting guest."""
    now = _utc_now()
    expires_at = (now + timedelta(seconds=ttl_seconds)).isoformat()
    ch_id = f"mch_{uuid.uuid4().hex[:8]}"

    if custom_prompt and custom_prompt.strip():
        phrase = custom_prompt.strip()
        return {
            "id": ch_id,
            "category": "speech",
            "type": "say_phrase",
            "instruction": f'Say aloud: "{phrase}"',
            "params": {"phrase": phrase},
            "ttl_seconds": ttl_seconds,
            "expires_at": expires_at,
        }

    chosen_cat = category if category in {"facial", "fingers", "speech"} else secrets.choice(
        ["facial", "fingers", "speech"]
    )

    if chosen_cat == "facial":
        if secrets.randbelow(2) == 0:
            direction = secrets.choice(["left", "right"])
            return {
                "id": ch_id,
                "category": "facial",
                "type": "turn_head",
                "instruction": f"Turn your head {direction}",
                "params": {"direction": direction},
                "ttl_seconds": ttl_seconds,
                "expires_at": expires_at,
            }
        return {
            "id": ch_id,
            "category": "facial",
            "type": "blink_twice",
            "instruction": "Blink twice naturally",
            "params": {"required_blinks": 2},
            "ttl_seconds": ttl_seconds,
            "expires_at": expires_at,
        }

    if chosen_cat == "fingers":
        count = 1 + secrets.randbelow(5)  # 1 to 5 fingers
        noun = "finger" if count == 1 else "fingers"
        return {
            "id": ch_id,
            "category": "fingers",
            "type": "show_fingers",
            "instruction": f"Show {count} {noun} to the camera",
            "params": {"target_fingers": count},
            "ttl_seconds": ttl_seconds,
            "expires_at": expires_at,
        }

    # Speech: random 4 digits or short phrase
    if secrets.randbelow(2) == 0:
        digits = "".join(str(secrets.randbelow(10)) for _ in range(4))
        spaced = " ".join(digits)
        return {
            "id": ch_id,
            "category": "speech",
            "type": "say_digits",
            "instruction": f"Say these digits aloud: {spaced}",
            "params": {"digits": digits, "display": spaced},
            "ttl_seconds": ttl_seconds,
            "expires_at": expires_at,
        }

    phrase = secrets.choice(_SAMPLE_PHRASES)
    return {
        "id": ch_id,
        "category": "speech",
        "type": "say_phrase",
        "instruction": f'Say aloud: "{phrase}"',
        "params": {"phrase": phrase},
        "ttl_seconds": ttl_seconds,
        "expires_at": expires_at,
    }


class MeetingRoomManager:
    """In-memory WebSocket room registry for Host <-> Guest signaling and live trust events."""

    def __init__(self) -> None:
        self.rooms: dict[str, dict[str, WebSocket]] = {}

    def create_room(self) -> str:
        code = "".join(str(secrets.randbelow(10)) for _ in range(4))
        room_id = f"verid-{code}"
        while room_id in self.rooms:
            code = "".join(str(secrets.randbelow(10)) for _ in range(4))
            room_id = f"verid-{code}"
        self.rooms[room_id] = {}
        return room_id

    async def connect(self, room_id: str, role: str, websocket: WebSocket) -> None:
        await websocket.accept()
        room = self.rooms.setdefault(room_id, {})
        room[role] = websocket
        await self.relay_to_peer(
            room_id,
            role,
            {"type": "peer_joined", "role": role, "room_id": room_id},
        )
        # If peer is already present, notify the newly joined side too
        other_role = "guest" if role == "host" else "host"
        if other_role in room:
            await websocket.send_json({"type": "peer_present", "role": other_role, "room_id": room_id})

    async def disconnect(self, room_id: str, role: str) -> None:
        room = self.rooms.get(room_id)
        if not room:
            return
        room.pop(role, None)
        await self.relay_to_peer(
            room_id,
            role,
            {"type": "peer_left", "role": role, "room_id": room_id},
        )
        if not room:
            self.rooms.pop(room_id, None)

    async def relay_to_peer(self, room_id: str, sender_role: str, message: dict[str, Any]) -> None:
        room = self.rooms.get(room_id, {})
        target_role = "guest" if sender_role == "host" else "host"
        peer_ws = room.get(target_role)
        if peer_ws is not None:
            try:
                await peer_ws.send_json(message)
            except Exception:
                pass

    async def send_to_role(self, room_id: str, target_role: str, message: dict[str, Any]) -> None:
        room = self.rooms.get(room_id, {})
        ws = room.get(target_role)
        if ws is not None:
            try:
                await ws.send_json(message)
            except Exception:
                pass

    async def broadcast_room(self, room_id: str, message: dict[str, Any]) -> None:
        room = self.rooms.get(room_id, {})
        for ws in list(room.values()):
            try:
                await ws.send_json(message)
            except Exception:
                pass


room_manager = MeetingRoomManager()
