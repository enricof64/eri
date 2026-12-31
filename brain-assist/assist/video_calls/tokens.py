# SPDX-License-Identifier: MPL-2.0
"""Tokens of the video calls. Standard library only (no JWT dependency).

* **Link token** (`?t=` of the guest/host link): `<call_id>.<kind>.<gen>.<exp>.<mac>`, `kind` is `g` (guest) or `h` (host),
  `gen` is the call's guest generation (a rotation makes older guest tokens useless), `mac` an HMAC-SHA256 under a sub-key
  derived from the LiveKit API secret. It proves the link was minted by this server and has not expired; whether the CALL
  is still alive is the store's word.
* **LiveKit access token**: an HS256 JWT in LiveKit's format (`iss` = API key, `sub` = identity, `video` grant). Minted only
  by the join route after the link token, the call state, the password and the lobby were checked.
* **E2EE key**: 32 random bytes, base64url, generated per call, put in the `#fragment` of the links and NEVER stored,
  logged or audited (`new_e2ee_key` is the only place that makes one).
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import re
import secrets
import time
from typing import Any, Dict, Optional, Tuple

from . import settings

CALL_ID = re.compile(r"^vc_[0-9a-f]{20}$")
WAIT_ID = re.compile(r"^w_[0-9a-f]{16}$")
E2EE_KEY = re.compile(r"^[A-Za-z0-9_-]{43}$")           # 32 bytes, base64url without padding
_LABEL_LINK = b"eri/video-call/link-token/v1"


def b64u(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).decode().rstrip("=")


def _unb64u(s: str) -> bytes:
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


def new_call_id() -> str:
    return "vc_" + secrets.token_hex(10)


def new_e2ee_key() -> str:
    return b64u(secrets.token_bytes(32))


def new_guest_id() -> str:
    return "g_" + secrets.token_hex(5)


def _subkey(label: bytes) -> bytes:
    secret = settings.api_secret().encode()
    if not secret:
        raise RuntimeError("video calls: no LiveKit API secret configured")
    return hmac.new(secret, label, hashlib.sha256).digest()


# ── link token ───────────────────────────────────────────────────────────────

def sign_link(call_id: str, kind: str, gen: int, exp: int) -> str:
    body = f"{call_id}.{kind}.{int(gen)}.{int(exp)}"
    mac = hmac.new(_subkey(_LABEL_LINK), body.encode(), hashlib.sha256).digest()
    return f"{body}.{b64u(mac)}"


def verify_link(token: str) -> Optional[Tuple[str, str, int, int]]:
    """`(call_id, kind, gen, exp)` of a token this server minted (expiry NOT checked here), else None. Constant-time MAC check."""
    try:
        if not isinstance(token, str) or len(token) > 160:
            return None
        call_id, kind, gen, exp, mac = token.split(".")
        if not CALL_ID.match(call_id) or kind not in ("g", "h") or not gen.isdigit() or not exp.isdigit():
            return None
        want = hmac.new(_subkey(_LABEL_LINK), f"{call_id}.{kind}.{gen}.{exp}".encode(), hashlib.sha256).digest()
        if not hmac.compare_digest(_unb64u(mac), want):
            return None
        return call_id, kind, int(gen), int(exp)
    except (ValueError, TypeError, RuntimeError):
        return None


# ── LiveKit access token ─────────────────────────────────────────────────────

def livekit_jwt(*, identity: str = "", name: str = "", video: Dict[str, Any], ttl_s: int, now: Optional[float] = None,
                metadata: str = "") -> str:
    """HS256 JWT signed with the LiveKit API secret. `video` is the grant (`roomJoin`, `room`, `canPublish`, ...)."""
    t = int(now if now is not None else time.time())
    claims: Dict[str, Any] = {"iss": settings.api_key(), "nbf": t - 5, "exp": t + int(ttl_s), "video": video}
    if identity:
        claims["sub"] = identity
    if name:
        claims["name"] = name
    if metadata:
        claims["metadata"] = metadata
    head = b64u(json.dumps({"alg": "HS256", "typ": "JWT"}, separators=(",", ":")).encode())
    pay = b64u(json.dumps(claims, separators=(",", ":")).encode())
    sig = hmac.new(settings.api_secret().encode(), f"{head}.{pay}".encode(), hashlib.sha256).digest()
    return f"{head}.{pay}.{b64u(sig)}"


def join_jwt(room: str, identity: str, name: str, ttl_s: int) -> str:
    return livekit_jwt(identity=identity, name=name, ttl_s=ttl_s,
                       video={"room": room, "roomJoin": True, "canPublish": True, "canSubscribe": True,
                              "canPublishData": True})


def recorder_jwt(room: str, recording_id: str, ttl_s: int = 4 * 3600) -> str:
    """The token of the HIDDEN recorder participant: it may subscribe and nothing else, and no other participant sees it.
    (LiveKit's `hidden` grant; the older `recorder` flag is deprecated and not used.) Spike item: confirm on a live server."""
    return livekit_jwt(identity="rec_" + recording_id, name="", ttl_s=ttl_s,
                       video={"room": room, "roomJoin": True, "canSubscribe": True, "canPublish": False,
                              "canPublishData": False, "hidden": True})


def admin_jwt(room: str = "", ttl_s: int = 60) -> str:
    """For this server's own calls to the room API: create/delete rooms (`roomCreate`) and list participants (`roomAdmin`)."""
    video: Dict[str, Any] = {"roomCreate": True, "roomList": True}
    if room:
        video.update({"room": room, "roomAdmin": True})
    return livekit_jwt(video=video, ttl_s=ttl_s)


# ── passwords ────────────────────────────────────────────────────────────────

def hash_password(pw: str) -> str:
    salt = secrets.token_bytes(16)
    return salt.hex() + ":" + hashlib.scrypt(pw.encode(), salt=salt, n=2 ** 14, r=8, p=1, dklen=32).hex()


def check_password(pw: str, stored: str) -> bool:
    try:
        salt_hex, h = stored.split(":", 1)
        got = hashlib.scrypt((pw or "").encode(), salt=bytes.fromhex(salt_hex), n=2 ** 14, r=8, p=1, dklen=32)
        return hmac.compare_digest(got, bytes.fromhex(h))
    except (ValueError, TypeError):
        return False
