# SPDX-License-Identifier: AGPL-3.0-only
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


# ── re-link relay (EXPERIMENT, SPEC §352) ───────────────────────────────────
# The owner signs in to Google inside the app; the app hands the Google cookies over ONCE and
# this module drives the bridge's provisioning login (`login/start/google`, the `cookies` step,
# then `display_and_wait` for the emoji the owner taps on the phone). The cookie values are
# in flight only: they are never stored, never logged, never put in an exception message and
# never echoed back (every error here carries cookie NAMES at most).
#
# The bridge's own schema (mautrix-gmessages `pkg/connector/login.go`, mautrix-go bridgev2):
# the first step is `cookies` (fields SID, HSID, OSID, SSID, APISID, SAPISID required,
# `__Secure-1PSIDTS` optional, URL = the Google account chooser), or, only when the bridge
# still holds valid cookies (state `gm-not-logged-in-can-repair`), straight an `emoji`
# `display_and_wait`, or `complete` when the stored cookies just work. The login to override
# is passed as `login_id=<existing login id>` (the bridge's own id, resolved here from `whoami`
# and never returned); without it the bridge would count a second login.

import json
import re
import secrets

_REQUIRED = ("SID", "HSID", "OSID", "SSID", "APISID", "SAPISID")
_OPTIONAL = ("__Secure-1PSIDTS", "__Secure-1PAPISID", "__Secure-3PAPISID", "__Secure-1PSID",
             "__Secure-3PSID", "__Secure-3PSIDTS")
_ALLOWED = frozenset(_REQUIRED + _OPTIONAL)
_NAME_RE = re.compile(r"^[A-Za-z0-9_.\-]{1,64}$")
MAX_BODY = 32 * 1024
_WAIT_S = 80.0

# One re-link at a time (brain-assist runs one worker): opaque flow token -> bridge process.
_flows: Dict[str, Dict[str, str]] = {}


class RelinkError(Exception):
    """`code` is stable and cookie-free; `message` is for logs/tests, never carries values."""

    def __init__(self, status: int, code: str, message: str = ""):
        super().__init__(message or code)
        self.status = status
        self.code = code


def reset_flows() -> None:
    _flows.clear()


def parse_cookies(text: str) -> Dict[str, str]:
    """Pasted cookies in any of the three common shapes: a JSON object, a cURL command
    (`-H 'cookie: ...'` / `-b '...'` / `--cookie '...'`) or a bare `name=value; name=value`
    header (optionally prefixed `Cookie:`). Returns every pair found; filtering is the caller's.
    Raises RelinkError('relink.cookies_unreadable') with no part of the text in it."""
    t = (text or "").strip()
    if not t:
        raise RelinkError(422, "relink.cookies_unreadable")
    pairs: Dict[str, str] = {}
    if t.startswith("{"):
        try:
            obj = json.loads(t)
        except ValueError:
            raise RelinkError(422, "relink.cookies_unreadable") from None
        if isinstance(obj, dict):
            for k, v in obj.items():
                if isinstance(k, str) and isinstance(v, str) and _NAME_RE.match(k):
                    pairs[k] = v
        if pairs:
            return pairs
        raise RelinkError(422, "relink.cookies_unreadable")
    header = t
    if t.lower().startswith("curl"):
        m = (re.search(r"""(?:-H|--header)\s+(['"])\s*cookie:\s*(.*?)\1""", t, re.I | re.S)
             or re.search(r"""(?:-b|--cookie)\s+(['"])(.*?)\1""", t, re.S))
        if not m:
            raise RelinkError(422, "relink.cookies_unreadable")
        header = m.group(2)
    elif t.lower().startswith("cookie:"):
        header = t[7:]
    for part in header.replace("\n", ";").split(";"):
        name, sep, value = part.strip().partition("=")
        name = name.strip()
        if sep and _NAME_RE.match(name):
            pairs[name] = value.strip().strip('"')
    if not pairs:
        raise RelinkError(422, "relink.cookies_unreadable")
    return pairs


def select_cookies(pairs: Dict[str, str]) -> Dict[str, str]:
    """Only the cookies the bridge uses; the rest of the Google jar stays out of the bridge."""
    chosen = {k: v for k, v in pairs.items() if k in _ALLOWED and v}
    missing = [k for k in _REQUIRED if k not in chosen]
    if missing:
        raise RelinkError(422, "relink.cookies_missing", "missing: " + ",".join(missing))
    return chosen


def _map_bridge_error(status: int, body: Any) -> RelinkError:
    errcode = str(body.get("errcode") or "") if isinstance(body, dict) else ""
    table = {
        "FI.MAU.GMESSAGES.PAIR_INCORRECT_EMOJI": (400, "relink.wrong_emoji"),
        "FI.MAU.GMESSAGES.PAIR_CANCELLED": (400, "relink.cancelled_on_phone"),
        "FI.MAU.GMESSAGES.PAIR_TIMEOUT": (400, "relink.timeout"),
        "FI.MAU.GMESSAGES.PAIR_INIT_TIMEOUT": (400, "relink.phone_not_responding"),
        "FI.MAU.GMESSAGES.PAIR_NO_DEVICES": (400, "relink.no_devices"),
        "FI.MAU.GMESSAGES.PAIR_PHONE_NOT_FOUND": (400, "relink.phone_not_found"),
        "FI.MAU.GMESSAGES.PAIR_PHONE_INACTIVE": (400, "relink.phone_inactive"),
        "FI.MAU.GMESSAGES.ACCOUNT_CANT_PAIR": (400, "relink.account_cant_pair"),
        "FI.MAU.BRIDGE.LOGIN_TIMED_OUT": (410, "relink.timeout"),
        "FI.MAU.BRIDGE.LOGIN_CANCELLED": (410, "relink.cancelled"),
    }
    if errcode in table:
        st, code = table[errcode]
        return RelinkError(st, code)
    # Unknown: the bridge's text can quote Google's answer; keep only its code and our status.
    log.warning("gmessages relink: bridge answered %s errcode=%s", status, errcode[:48])
    return RelinkError(502, "relink.bridge_error")


async def _post(path: str, *, json_body: Optional[Dict[str, Any]] = None, timeout: float = 20.0) -> Dict[str, Any]:
    try:
        r = await http.client().post(_prov(path), headers=_headers(), json=json_body, timeout=timeout)
    except httpx.TimeoutException:
        raise RelinkError(504, "relink.pending") from None
    except httpx.HTTPError as e:
        log.warning("gmessages relink: bridge unreachable (%s)", type(e).__name__)
        raise RelinkError(502, "relink.bridge_unreachable") from None
    try:
        body = r.json()
    except ValueError:
        body = {}
    if r.status_code >= 400:
        raise _map_bridge_error(r.status_code, body)
    return body if isinstance(body, dict) else {}


def _normalize(flow: str, resp: Dict[str, Any]) -> Dict[str, Any]:
    """The bridge's step -> what the app needs. Remembers the step id server-side."""
    typ = str(resp.get("type") or "")
    state = _flows.get(flow, {})
    if typ == "complete":
        _flows.pop(flow, None)
        reset_cache()
        return {"flow": flow, "step": "done"}
    state["step_id"] = str(resp.get("step_id") or "")
    state["step_type"] = typ
    _flows[flow] = state
    if typ == "cookies":
        params = resp.get("cookies") if isinstance(resp.get("cookies"), dict) else {}
        fields = [str(f.get("id")) for f in (params.get("fields") or []) if isinstance(f, dict) and f.get("id")]
        return {"flow": flow, "step": "cookies", "login_url": str(params.get("url") or ""), "fields": fields}
    if typ == "display_and_wait":
        params = resp.get("display_and_wait") if isinstance(resp.get("display_and_wait"), dict) else {}
        if params.get("type") == "emoji":
            state["emoji"] = str(params.get("data") or "")
            return {"flow": flow, "step": "emoji", "emoji": state["emoji"]}
    _flows.pop(flow, None)
    raise RelinkError(502, "relink.unsupported_step")


def _need() -> None:
    if not configured():
        raise RelinkError(503, "relink.not_configured")


async def start_relink() -> Dict[str, Any]:
    _need()
    who = await whoami()
    if who is None:
        raise RelinkError(502, "relink.bridge_unreachable")
    override = ""
    for lg in (who.get("logins") or []):
        st = lg.get("state") if isinstance(lg.get("state"), dict) else {}
        if str(st.get("state_event") or "") in _NEEDS_RELINK or str(st.get("user_action") or "") == "RELOGIN":
            override = str(lg.get("id") or "")
            break
    for old in list(_flows):          # one at a time: a new start abandons the previous process
        await cancel(old)
    q = f"user_id={quote(_owner(), safe='')}" + (f"&login_id={quote(override, safe='')}" if override else "")
    resp = await _post(f"login/start/google?{q}")
    flow = secrets.token_urlsafe(12)
    _flows[flow] = {"pid": str(resp.get("login_id") or "")}
    return _normalize(flow, resp)


def _state(flow: str) -> Dict[str, str]:
    st = _flows.get(flow)
    if not st or not st.get("pid"):
        raise RelinkError(404, "relink.unknown_flow")
    return st


async def submit_cookies(flow: str, pairs: Dict[str, str]) -> Dict[str, Any]:
    _need()
    st = _state(flow)
    if st.get("step_type") != "cookies":
        raise RelinkError(409, "relink.wrong_step")
    chosen = select_cookies(pairs)
    resp = await _post(f"login/step/{quote(st['pid'], safe='')}/{quote(st['step_id'], safe='')}/cookies?user_id={quote(_owner(), safe='')}",
                       json_body=chosen, timeout=60.0)
    return _normalize(flow, resp)


async def wait_for_emoji(flow: str) -> Dict[str, Any]:
    """Long poll (the owner taps the emoji on the phone). Re-pollable: the bridge keeps the
    step running when this request times out. `pending` = ask again."""
    _need()
    st = _state(flow)
    if st.get("step_type") != "display_and_wait":
        raise RelinkError(409, "relink.wrong_step")
    try:
        resp = await _post(f"login/step/{quote(st['pid'], safe='')}/{quote(st['step_id'], safe='')}/display_and_wait?user_id={quote(_owner(), safe='')}",
                           timeout=_WAIT_S)
    except RelinkError as e:
        if e.code == "relink.pending":
            return {"flow": flow, "step": "pending", "emoji": st.get("emoji", "")}
        _flows.pop(flow, None)
        raise
    return _normalize(flow, resp)


async def cancel(flow: str) -> None:
    st = _flows.pop(flow, None)
    if not st or not st.get("pid") or not configured():
        return
    try:
        await http.client().post(_prov(f"login/cancel/{quote(st['pid'], safe='')}?user_id={quote(_owner(), safe='')}"), headers=_headers(), timeout=8.0)
    except httpx.HTTPError:
        pass
    reset_cache()
