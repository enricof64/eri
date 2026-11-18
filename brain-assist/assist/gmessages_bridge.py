"""Health of the Google Messages (SMS/RCS) bridge, read from its provisioning API.

Why this exists: `mautrix-gmessages` is paired with the owner's Google account and Google
unpairs it every few weeks (BAD_CREDENTIALS, `gm-not-logged-in-can-reauth`). For days nobody
noticed: the messages simply stopped arriving. ERI Messaggi now asks brain-assist for the
state and shows a banner; the app never talks to the bridge and never sees its secret.

Reads only (`GET /_matrix/provision/v3/whoami`). Configuration, no defaults (an install has
its own bridge address):

- `GMESSAGES_PROVISIONING_URL`: e.g. `http://<bridge>:29336` (the bridge must be reachable
  from brain-assist: put it on `eri-bus` in the Matrix compose project).
- `GMESSAGES_PROVISIONING_SECRET_FILE` (or `GMESSAGES_PROVISIONING_SECRET`): the bridge's
  `provisioning.shared_secret`. Never logged, never returned.
- `MATRIX_MONICA_OWNER_MXID`: whose logins to look at (already set for the Matrix/Monica job).

Anything not configured or not reachable is `unknown`: the app shows nothing for it. A false
alarm would train the owner to ignore the banner; a transient reconnect is not "disconnected".
The bridge login id and name are the owner's Google address: they are used server-side only
and never leave this module.
"""
from __future__ import annotations

import logging
import os
import time
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import quote

import httpx

from . import http
from .matrix import monica_sync as ms

log = logging.getLogger("brain-assist.gmessages")

CONNECTED = "connected"
DISCONNECTED = "disconnected"
UNKNOWN = "unknown"

# bridgev2 `state_event` values: BAD_CREDENTIALS and LOGGED_OUT mean the owner has to act;
# STARTING/CONNECTING/BACKFILLING/CONNECTED/TRANSIENT_DISCONNECT mean it is working or will
# recover alone; UNKNOWN_ERROR is not something re-linking is known to fix.
_NEEDS_RELINK = {"BAD_CREDENTIALS", "LOGGED_OUT"}
_OK = {"CONNECTED", "BACKFILLING", "STARTING", "CONNECTING", "TRANSIENT_DISCONNECT"}

_CACHE_TTL_S = 45.0
_cache: Optional[Tuple[float, Dict[str, Any]]] = None


def reset_cache() -> None:
    global _cache
    _cache = None


def _url() -> str:
    return (os.environ.get("GMESSAGES_PROVISIONING_URL") or "").strip().rstrip("/")


def _secret() -> str:
    s = (os.environ.get("GMESSAGES_PROVISIONING_SECRET") or "").strip()
    if s:
        return s
    path = (os.environ.get("GMESSAGES_PROVISIONING_SECRET_FILE") or "").strip()
    if not path:
        return ""
    try:
        with open(path, encoding="utf-8") as fh:
            return fh.read().strip()
    except OSError:
        return ""


def _owner() -> str:
    # brain-assist's env helper adds the `MATRIX_MONICA_` prefix: the one owner mxid this
    # install has is `MATRIX_MONICA_OWNER_MXID` (same value `matrix-login-proxy` gets as OWNER_MXID).
    return ms.owner_mxid()


def configured() -> bool:
    return bool(_url() and _secret() and _owner())


def _headers() -> Dict[str, str]:
    return {"Authorization": f"Bearer {_secret()}"}


def _prov(path: str) -> str:
    return f"{_url()}/_matrix/provision/v3/{path}"


async def whoami() -> Optional[Dict[str, Any]]:
    """The bridge's own `whoami` for the owner, or None when it cannot be read."""
    if not configured():
        return None
    try:
        r = await http.client().get(_prov(f"whoami?user_id={quote(_owner(), safe='')}"),
                                    headers=_headers(), timeout=8.0)
        r.raise_for_status()
        body = r.json()
        return body if isinstance(body, dict) else None
    except (httpx.HTTPError, ValueError) as e:
        log.warning("gmessages whoami failed: %s", type(e).__name__)
        return None


def classify(logins: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Worst login wins (the install may bridge more than one SMS number). Returns the
    public shape: `status`, a coarse `reason` (the bridge's own error code, which carries no
    personal data) and `can_relink`."""
    if not logins:
        return {"status": DISCONNECTED, "reason": "no_login", "can_relink": True}
    worst: Optional[Dict[str, Any]] = None
    saw_ok = False
    for lg in logins:
        st = lg.get("state") if isinstance(lg.get("state"), dict) else {}
        event = str(st.get("state_event") or lg.get("state_event") or "")
        action = str(st.get("user_action") or "")
        if event in _NEEDS_RELINK or action == "RELOGIN":
            worst = {"status": DISCONNECTED, "reason": str(st.get("error") or event or "relogin")[:64],
                     "can_relink": True}
            break
        if event in _OK:
            saw_ok = True
    if worst:
        return worst
    if saw_ok:
        return {"status": CONNECTED, "reason": "", "can_relink": False}
    return {"status": UNKNOWN, "reason": "", "can_relink": False}


async def status(*, force: bool = False) -> Dict[str, Any]:
    global _cache
    now = time.monotonic()
    if not force and _cache and now - _cache[0] < _CACHE_TTL_S:
        return dict(_cache[1])
    who = await whoami()
    if who is None:
        result: Dict[str, Any] = {"status": UNKNOWN, "reason": "", "can_relink": False}
        # An unreadable bridge is not cached for long: the next resume should retry.
        _cache = (now - _CACHE_TTL_S + 5.0, result)
        return dict(result)
    logins = who.get("logins")
    result = classify(logins if isinstance(logins, list) else [])
    _cache = (now, result)
    return dict(result)
