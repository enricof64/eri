# SPDX-License-Identifier: MPL-2.0
"""Thin client of LiveKit's room API (Twirp over HTTP, JSON). Best effort: a failure is logged as a code, never raised to a guest.

Tests replace `_post`. The admin token is minted per call (`tokens.admin_jwt`), 60 s of life.
"""
from __future__ import annotations

import json
import logging
from typing import Any, Dict, Optional

from .. import http
from . import settings, tokens

log = logging.getLogger("brain-assist.video_calls")
SERVICE = "livekit.RoomService"


async def _post(method: str, body: Dict[str, Any], room: str = "") -> Optional[Dict[str, Any]]:
    base = settings.livekit_api_url()
    if not base:
        return None
    try:
        r = await http.client().post(f"{base}/twirp/{SERVICE}/{method}", content=json.dumps(body),
                                     headers={"Authorization": "Bearer " + tokens.admin_jwt(room),
                                              "Content-Type": "application/json"}, timeout=8.0)
        if r.status_code >= 400:
            log.warning("livekit %s: HTTP %s", method, r.status_code)
            return None
        return r.json() if r.content else {}
    except Exception as e:  # noqa: BLE001 - the media server being down must not break the API
        log.warning("livekit %s failed: %s", method, type(e).__name__)
        return None


async def ensure_room(call: Dict[str, Any], metadata: str = "") -> bool:
    """Create the room (idempotent in LiveKit) with the call's participant cap. `room.auto_create` is off in our config,
    so a room exists only through here."""
    r = await _post("CreateRoom", {"name": call["id"], "max_participants": int(call["max_participants"]),
                                   "empty_timeout": 300, "departure_timeout": 30, "metadata": metadata})
    return r is not None


async def delete_room(call_id: str) -> bool:
    return await _post("DeleteRoom", {"room": call_id}, call_id) is not None


async def participant_count(call_id: str) -> Optional[int]:
    r = await _post("ListParticipants", {"room": call_id}, call_id)
    if r is None:
        return None
    return len([p for p in r.get("participants", []) if not (p.get("permission") or {}).get("hidden")])


async def set_metadata(call_id: str, metadata: str) -> bool:
    return await _post("UpdateRoomMetadata", {"room": call_id, "metadata": metadata}, call_id) is not None
