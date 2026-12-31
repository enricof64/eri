# SPDX-License-Identifier: MPL-2.0
"""Environment knobs of the video calls. Everything is read at call time (tests and a restart-free operator rely on it).

Secrets are read from files only (`LIVEKIT_API_SECRET_FILE`): there is no `LIVEKIT_API_SECRET` variable.
"""
from __future__ import annotations

import logging
import os
from urllib.parse import urlsplit

log = logging.getLogger("brain-assist.video_calls")


def _env(name: str, default: str = "") -> str:
    return (os.environ.get(name) or default).strip()


def _int(name: str, default: int, lo: int, hi: int) -> int:
    try:
        return max(lo, min(hi, int(_env(name) or default)))
    except ValueError:
        return default


def _file(name: str) -> str:
    p = _env(name)
    if not p:
        return ""
    try:
        with open(p, "r", encoding="utf-8") as f:
            return f.read().strip()
    except OSError:
        log.warning("video calls: %s is set but the file cannot be read (path and permissions: the brain-assist user needs read access)", name)
        return ""


def enabled() -> bool:
    return _env("VIDEO_CALLS_ENABLED").lower() in ("1", "true", "yes", "on")


def store_path() -> str:
    return _env("VIDEO_CALL_STORE", "/data/video_calls.sqlite")


def base_url() -> str:
    """`https://calls.example.org` (no trailing slash): the origin the links are built from. NEVER derived from a request."""
    u = _env("VIDEO_CALL_BASE_URL").rstrip("/")
    p = urlsplit(u)
    return u if p.scheme in ("http", "https") and p.netloc and not p.path.strip("/") else ""


def public_host() -> str:
    """The host the public pages answer on: `VIDEO_CALL_PUBLIC_HOST`, else the host of the base URL. Lower case, no port."""
    h = _env("VIDEO_CALL_PUBLIC_HOST") or (urlsplit(base_url()).hostname or "")
    return h.lower().split(":", 1)[0]


def allow_any_host() -> bool:
    """Development: serve `/c/*` on any Host. Production sets a public host and leaves this off."""
    return _env("VIDEO_CALL_ALLOW_ANY_HOST").lower() in ("1", "true", "yes", "on")


def livekit_url() -> str:
    """The `wss://` (or `ws://`) address the BROWSER connects to."""
    u = _env("LIVEKIT_URL").rstrip("/")
    return u if urlsplit(u).scheme in ("ws", "wss") and urlsplit(u).netloc else ""


def livekit_api_url() -> str:
    """The `http(s)://` address brain-assist calls the room API on (inside the Docker network)."""
    u = _env("LIVEKIT_API_URL")
    if not u:
        u = livekit_url().replace("wss://", "https://", 1).replace("ws://", "http://", 1)
    return u.rstrip("/")


def _keys_file() -> tuple:
    """`(key, secret)` from LiveKit's own key-file format: one line `<key>: <secret>` (the file the LiveKit container reads)."""
    for line in _file("LIVEKIT_KEYS_FILE").splitlines():
        k, sep, v = line.partition(":")
        if sep and k.strip() and v.strip() and not k.strip().startswith("#"):
            return k.strip(), v.strip()
    return "", ""


def api_key() -> str:
    return _env("LIVEKIT_API_KEY") or _file("LIVEKIT_API_KEY_FILE") or _keys_file()[0]


def api_secret() -> str:
    return _file("LIVEKIT_API_SECRET_FILE") or _keys_file()[1]


def configured() -> bool:
    return bool(base_url() and livekit_url() and api_key() and api_secret())


def default_ttl_s() -> int:
    return _int("VIDEO_CALL_TTL_S", 3600, 60, 7 * 86400)


def max_ttl_s() -> int:
    return max(default_ttl_s(), _int("VIDEO_CALL_MAX_TTL_S", 86400, 60, 30 * 86400))


def max_participants() -> int:
    return _int("VIDEO_CALL_MAX_PARTICIPANTS", 8, 2, 50)


def join_token_ttl_s() -> int:
    return _int("VIDEO_CALL_JOIN_TOKEN_TTL_S", 3600, 60, 86400)


def create_per_hour() -> int:
    return _int("VIDEO_CALL_CREATE_PER_HOUR", 20, 1, 1000)


def max_active() -> int:
    return _int("VIDEO_CALL_MAX_ACTIVE", 5, 1, 100)


def join_per_min() -> int:
    return _int("VIDEO_CALL_JOIN_PER_MIN", 20, 1, 1000)


def password_fails() -> int:
    """Wrong passwords per client address and call in 10 minutes before that address is locked out of the call."""
    return _int("VIDEO_CALL_PASSWORD_FAILS", 5, 1, 100)


def worker_tick_s() -> int:
    return _int("VIDEO_CALL_TICK_S", 30, 1, 3600)


def worker_on() -> bool:
    return _env("VIDEO_CALL_WORKER", "1").lower() not in ("0", "false", "no")


def retention_s() -> int:
    """How long an ended call's row (without any name or key) stays before it is deleted."""
    return _int("VIDEO_CALL_RETENTION_DAYS", 7, 1, 365) * 86400


def recording_enabled() -> bool:
    """`VIDEO_CALLS_RECORDING_ENABLED` (default off): the host's record button. Needs a recorder backend (`recorder.install`)."""
    return _env("VIDEO_CALLS_RECORDING_ENABLED").lower() in ("1", "true", "yes", "on")


def recording_keep_days() -> int:
    """Days the raw audio of a recorded call is kept before it is purged (the transcript follows the `calls` retention)."""
    return _int("VIDEO_CALL_RECORDING_KEEP_DAYS", 7, 1, 90)


def recording_dir() -> str:
    """Where a recorder writes the raw audio (one folder per recording). Only this folder is ever purged from."""
    return _env("VIDEO_CALL_RECORDING_DIR", "/data/video_recordings").rstrip("/") or "/data/video_recordings"


def recording_note_category() -> str:
    """The Notes folder (category) the finished call note goes to."""
    return _env("VIDEO_CALL_NOTE_CATEGORY", "Calls")[:80] or "Calls"


def recording_attempts() -> int:
    """How many times the processing of one recording is tried (5 minutes apart, doubling) before it is marked failed."""
    return _int("VIDEO_CALL_RECORDING_ATTEMPTS", 3, 1, 10)


def e2ee_off_allowed() -> bool:
    """`VIDEO_CALLS_E2EE_OFF` (default off): may a call be made WITHOUT end-to-end encryption? Apps keep their toggle locked on
    unless this is true (capability `video_calls_e2ee_off`); the server refuses `e2ee: false` unless it is."""
    return _env("VIDEO_CALLS_E2EE_OFF").lower() in ("1", "true", "yes", "on")
