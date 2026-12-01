# SPDX-License-Identifier: AGPL-3.0-only
"""Reply to an SMS/RCS from the web dashboard (SPEC 440).

The conversation list of the dashboard is the server copy of the phone's SMS (`brain_phone_sms`,
SPEC 360.7), keyed by `conv_key`: the last 9 digits of the number (`123456789`), `s:<short code>`
or `a:<alphanumeric sender id>`. Only the first kind is a person: the other two cannot be answered.

To SEND, the message goes into the Matrix portal room of that conversation, written by the OWNER's
own Matrix account: `mautrix-gmessages` forwards only what a logged-in bridge user writes, so the
bot token brain-assist uses to read would be ignored. The owner token is a dedicated device
(`MATRIX_OWNER_TOKEN` / `MATRIX_OWNER_TOKEN_FILE`), checked with `whoami` against
`MATRIX_MONICA_OWNER_MXID` before the first use. The bridge then sends from the phone: as SMS in an
SMS conversation, as RCS in an RCS one (it sets `ForceRCS` only for RCS portals), so the phone must
be on and linked.

Privacy: the text is passed to Matrix and nowhere else. It is never logged, never put in an error,
never kept (the idempotency table holds the client id and the event id, not the text).
"""
from __future__ import annotations

import asyncio
import hashlib
import logging
import os
import re
import time
from typing import Any, Dict, List, Optional, Tuple

from . import gmessages_bridge
from .errors import ApiError
from .matrix import client as mx
from .matrix import monica_sync as ms

log = logging.getLogger("brain-assist.sms_reply")

MAX_TEXT = 1000
_NUMERIC_KEY = re.compile(r"^\d{9}$")
_ROOM_TTL_S = 600.0
_RESCAN_MIN_S = 60.0
_DONE_TTL_S = 3600.0

_rooms: Dict[str, List[str]] = {}          # phone key -> gmessages 1:1 room ids
_rooms_at = 0.0
_scan_lock = asyncio.Lock()
_non_bridge: set = set()                    # rooms known not to be gmessages portals
_done: Dict[str, Tuple[float, Dict[str, Any]]] = {}   # (user|client_id) -> (when, result)
_inflight: set = set()
_owner_checked = ""


def reset() -> None:
    global _rooms, _rooms_at, _owner_checked
    _rooms, _rooms_at, _owner_checked = {}, 0.0, ""
    _non_bridge.clear()
    _done.clear()
    _inflight.clear()


# ── configuration ───────────────────────────────────────────────────────────

def enabled() -> bool:
    return os.environ.get("SMS_REPLY_ENABLED", "").strip().lower() in ("1", "true", "yes", "on")


def _owner_token() -> str:
    t = os.environ.get("MATRIX_OWNER_TOKEN", "").strip()
    if t:
        return t
    f = os.environ.get("MATRIX_OWNER_TOKEN_FILE", "").strip()
    if not f:
        return ""
    try:
        with open(f, encoding="utf-8") as fh:
            return fh.read().strip()
    except OSError:
        return ""


def configured() -> bool:
    return bool(mx.homeserver() and _owner_token() and ms.owner_mxid())


def replyable(conv_key: str) -> bool:
    """A person's number only; a short code (`s:`) or alphanumeric sender (`a:`) is not."""
    return bool(_NUMERIC_KEY.match(conv_key or ""))


def _client() -> mx.MatrixClient:
    return mx.MatrixClient(access_token=_owner_token())


# ── conversation key -> portal room ─────────────────────────────────────────

def _is_gmessages_portal(state: List[Dict[str, Any]]) -> bool:
    for ev in state:
        if ev.get("type") in ("m.bridge", "uk.half-shot.bridge"):
            c = ev.get("content") or {}
            proto = (c.get("protocol") or {}).get("id")
            if proto == "gmessages" or "gmessages" in str(ev.get("state_key") or ""):
                return True
    return False


def room_phone_key(state: List[Dict[str, Any]], owner: str) -> Optional[str]:
    """The phone key of a 1:1 gmessages portal, else None (group, other protocol, no number)."""
    if not _is_gmessages_portal(state):
        return None
    if ms.distinct_person_count(state, "", owner, None) != 2:
        return None
    return ms.phone_key_for_room(state)


async def _scan(c: mx.MatrixClient, owner: str) -> Dict[str, List[str]]:
    rooms = [r for r in await c.joined_rooms() if r not in _non_bridge]
    out: Dict[str, List[str]] = {}
    sem = asyncio.Semaphore(6)

    async def one(room_id: str) -> None:
        async with sem:
            try:
                state = await c.room_state(room_id)
            except ApiError:
                return
        if not _is_gmessages_portal(state):
            _non_bridge.add(room_id)
            return
        key = room_phone_key(state, owner)
        if key:
            out.setdefault(key, []).append(room_id)

    await asyncio.gather(*(one(r) for r in rooms))
    return out


async def room_for(c: mx.MatrixClient, conv_key: str, owner: str) -> str:
    """The one portal room of this conversation. 404 no room, 409 when two match."""
    global _rooms, _rooms_at
    now = time.monotonic()
    async with _scan_lock:
        stale = now - _rooms_at > _ROOM_TTL_S
        if conv_key not in _rooms and now - _rooms_at > _RESCAN_MIN_S:
            stale = True
        if stale:
            found = await _scan(c, owner)
            _rooms, _rooms_at = found, time.monotonic()
    hits = _rooms.get(conv_key, [])
    if not hits:
        raise ApiError(404, "sms.no_room", "no bridge conversation for this number")
    if len(set(hits)) > 1:
        raise ApiError(409, "sms.room_ambiguous", "more than one bridge conversation for this number")
    return hits[0]


# ── sending ─────────────────────────────────────────────────────────────────

def _txn(user_id: str, client_id: str) -> str:
    return "eri-sms-" + hashlib.sha256(f"{user_id}\x00{client_id}".encode()).hexdigest()[:32]


async def capability() -> Dict[str, Any]:
    """What the UI may offer: `available` (switched on and fully configured) and the bridge state."""
    if not (enabled() and configured()):
        return {"available": False, "bridge": "unknown", "reason": "disabled" if not enabled() else "not_configured"}
    st = await gmessages_bridge.status()
    return {"available": True, "bridge": st.get("status", "unknown"), "reason": ""}


async def send(user_id: str, conv_key: str, text: str, client_id: str) -> Dict[str, Any]:
    """Send `text` to the conversation. Idempotent per (`user_id`, `client_id`)."""
    global _owner_checked
    if not enabled():
        raise ApiError(503, "sms.send_disabled", "sending SMS from the web is switched off")
    if not configured():
        raise ApiError(503, "sms.not_configured", "Matrix owner account is not configured")
    if not replyable(conv_key):
        raise ApiError(422, "sms.not_replyable", "short codes and sender names cannot be answered")
    text = text.strip()
    if not text:
        raise ApiError(422, "sms.empty", "message is empty")

    idem = f"{user_id}\x00{client_id}"
    now = time.monotonic()
    for k in [k for k, (t0, _r) in _done.items() if now - t0 > _DONE_TTL_S]:
        _done.pop(k, None)
    if idem in _done:
        return dict(_done[idem][1], duplicate=True)
    if idem in _inflight:
        raise ApiError(409, "sms.in_progress", "this message is already being sent")
    _inflight.add(idem)
    try:
        st = await gmessages_bridge.status(force=True)
        if st.get("status") == gmessages_bridge.DISCONNECTED:
            raise ApiError(409, "sms.bridge_disconnected", "the Google Messages link has expired")
        owner = ms.owner_mxid()
        c = _client()
        try:
            if _owner_checked != owner:
                if await c.whoami() != owner:
                    raise ApiError(503, "sms.token_mismatch", "the Matrix owner token is not the owner's")
                _owner_checked = owner
            room = await room_for(c, conv_key, owner)
            event_id = await c.send_text(room, text, _txn(user_id, client_id))
        except mx.MatrixError as e:
            log.warning("sms reply matrix error=%s", e.code)
            raise ApiError(502, "sms.send_failed", "the message was not accepted")
        except ApiError:
            raise
        except Exception as e:  # network, decoding: never include the text
            log.warning("sms reply failed error=%s", type(e).__name__)
            raise ApiError(502, "sms.send_failed", "the message was not accepted")
        result = {"status": "sent", "event_id": event_id, "duplicate": False}
        _done[idem] = (time.monotonic(), {"status": "sent", "event_id": event_id})
        return result
    finally:
        _inflight.discard(idem)
