# SPDX-License-Identifier: AGPL-3.0-only
"""Generic Matrix-bridge provisioning proxy (mautrix bridgev2): status, in-app login, logout.

`gmessages_bridge.py` was written for one bridge (Google Messages). The Instagram bridge
(`mautrix-instagram`, same bridgev2 provisioning API) needs the same thing plus a guided login
inside ERI Messaggi, so the bridge-independent part lives here and each bridge is one entry of
`SPECS`. Nothing in this module is Instagram logic apart from the flow names.

The app never talks to a bridge and never sees its secret; brain-assist is the only client of
the provisioning API (`/_matrix/provision/v3/...`) and answers the owner only.

Configuration per bridge (no defaults: an install has its own bridge address), with the
prefix of the bridge's `SPECS` entry, e.g. `MAUTRIX_INSTAGRAM`:

- `<PREFIX>_URL`: `http://<bridge>:<port>`, reachable from brain-assist (bridge on `eri-bus`).
- `<PREFIX>_SECRET_FILE` (or `<PREFIX>_SECRET`): the bridge's `provisioning.shared_secret`.
- `<PREFIX>_METHODS` (optional): comma list of the login methods offered (default: all of them).
- `MATRIX_MONICA_OWNER_MXID`: whose logins to manage (the one owner of the install).

Unconfigured = the bridge does not exist for the app (it is not listed at all).

Secrets and credentials: the bridge secret is never logged or returned. Passwords, 2FA codes
and cookies that the owner types in the app are forwarded to the bridge once and forgotten:
never stored, never logged, never in an exception message, never echoed. Errors carry stable
codes and, at most, the bridge's own machine `errcode` (no free text, which can quote the account).
"""
from __future__ import annotations

import logging
import os
import re
import secrets
import time
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import quote

import httpx

from . import gmessages_bridge, http
from .matrix import monica_sync as ms

log = logging.getLogger("brain-assist.bridge")

CONNECTED = "connected"
EXPIRED = "expired"          # the bridge needs the owner to log in again
NOT_LINKED = "not_linked"    # no login at all
UNKNOWN = "unknown"          # not readable right now: the app shows nothing

_NEEDS_RELOGIN = {"BAD_CREDENTIALS", "LOGGED_OUT"}
_OK = {"CONNECTED", "BACKFILLING", "STARTING", "CONNECTING", "TRANSIENT_DISCONNECT"}
_CACHE_TTL_S = 45.0
MAX_BODY = 32 * 1024
MAX_VALUE = 8 * 1024
_WAIT_S = 80.0
_ERRCODE_RE = re.compile(r"^[A-Z0-9_.]{1,64}$")
_ID_RE = re.compile(r"^[A-Za-z0-9_.\-]{1,64}$")


@dataclass(frozen=True)
class Spec:
    id: str
    name: str
    env_prefix: str
    # app-facing method -> the bridge's login flow id
    flows: Dict[str, str]
    show_account: bool = True


SPECS: Dict[str, Spec] = {
    "instagram": Spec(
        id="instagram", name="Instagram", env_prefix="MAUTRIX_INSTAGRAM",
        flows={"cookies": "instagram", "password": "instagram-password", "android": "android"},
    ),
}


class BridgeError(Exception):
    """`code` is stable and credential-free; `message` is for logs/tests only."""

    def __init__(self, status: int, code: str, message: str = ""):
        super().__init__(message or code)
        self.status = status
        self.code = code


# ── configuration ───────────────────────────────────────────────────────────

def spec(bridge_id: str) -> Spec:
    s = SPECS.get(bridge_id)
    if s is None or not configured(s):
        raise BridgeError(404, "bridge.not_configured")
    return s


def _env(s: Spec, name: str) -> str:
    return (os.environ.get(f"{s.env_prefix}_{name}") or "").strip()


def _url(s: Spec) -> str:
    return _env(s, "URL").rstrip("/")


def _secret(s: Spec) -> str:
    v = _env(s, "SECRET")
    if v:
        return v
    path = _env(s, "SECRET_FILE")
    if not path:
        return ""
    try:
        with open(path, encoding="utf-8") as fh:
            return fh.read().strip()
    except OSError:
        return ""


def _owner() -> str:
    return ms.owner_mxid()


def configured(s: Spec) -> bool:
    return bool(_url(s) and _secret(s) and _owner())


def configured_specs() -> List[Spec]:
    return [s for s in SPECS.values() if configured(s)]


def methods(s: Spec) -> List[str]:
    raw = _env(s, "METHODS")
    if not raw:
        return list(s.flows)
    want = [m.strip() for m in raw.split(",")]
    return [m for m in s.flows if m in want]


def _prov(s: Spec, path: str) -> str:
    return f"{_url(s)}/_matrix/provision/v3/{path}"


def _headers(s: Spec) -> Dict[str, str]:
    return {"Authorization": f"Bearer {_secret(s)}"}


def _uq() -> str:
    return f"user_id={quote(_owner(), safe='')}"


# ── status ──────────────────────────────────────────────────────────────────

_cache: Dict[str, Tuple[float, Dict[str, Any]]] = {}


def reset_cache() -> None:
    _cache.clear()


async def whoami(s: Spec) -> Optional[Dict[str, Any]]:
    try:
        r = await http.client().get(_prov(s, f"whoami?{_uq()}"), headers=_headers(s), timeout=8.0)
        r.raise_for_status()
        body = r.json()
        return body if isinstance(body, dict) else None
    except (httpx.HTTPError, ValueError) as e:
        log.warning("%s whoami failed: %s", s.id, type(e).__name__)
        return None


def _state_of(lg: Dict[str, Any]) -> Tuple[str, str, str]:
    st = lg.get("state") if isinstance(lg.get("state"), dict) else {}
    return (str(st.get("state_event") or lg.get("state_event") or ""),
            str(st.get("error") or ""), str(st.get("user_action") or ""))


def _account(lg: Dict[str, Any]) -> str:
    prof = lg.get("profile") if isinstance(lg.get("profile"), dict) else {}
    for v in (lg.get("name"), prof.get("username"), prof.get("name")):
        if isinstance(v, str) and v.strip():
            return v.strip()[:64]
    return ""


def classify(logins: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Worst login wins. Public shape: `status`, a coarse `reason` (the bridge's own error code)
    and `account` (the bridge's display name for the login, '' when unknown)."""
    if not logins:
        return {"status": NOT_LINKED, "reason": "", "account": ""}
    saw_ok = False
    account = ""
    for lg in logins:
        if not isinstance(lg, dict):
            continue
        event, error, action = _state_of(lg)
        account = account or _account(lg)
        if event in _NEEDS_RELOGIN or action == "RELOGIN":
            return {"status": EXPIRED, "reason": (error or event or "relogin")[:64], "account": _account(lg)}
        if event in _OK:
            saw_ok = True
    if saw_ok:
        return {"status": CONNECTED, "reason": "", "account": account}
    return {"status": UNKNOWN, "reason": "", "account": ""}


async def status(bridge_id: str, *, force: bool = False) -> Dict[str, Any]:
    s = spec(bridge_id)
    now = time.monotonic()
    hit = _cache.get(s.id)
    if not force and hit and now - hit[0] < _CACHE_TTL_S:
        return dict(hit[1])
    who = await whoami(s)
    if who is None:
        res: Dict[str, Any] = {"status": UNKNOWN, "reason": "", "account": ""}
        _cache[s.id] = (now - _CACHE_TTL_S + 5.0, res)      # retry soon
    else:
        logins = who.get("logins")
        res = classify(logins if isinstance(logins, list) else [])
        _cache[s.id] = (now, res)
    out = dict(res)
    if not s.show_account:
        out["account"] = ""
    return out


async def describe(s: Spec, *, force: bool = False) -> Dict[str, Any]:
    st = await status(s.id, force=force)
    return {"id": s.id, "name": s.name, **st, "login_methods": methods(s), "can_logout": True}


async def list_bridges() -> List[Dict[str, Any]]:
    """Every bridge this install offers, for the app's «linked accounts» screen. Google Messages
    is listed through its own module (its login is the re-link relay, SPEC 352)."""
    out: List[Dict[str, Any]] = []
    if gmessages_bridge.configured():
        g = await gmessages_bridge.status()
        gs = {"connected": CONNECTED, "unknown": UNKNOWN}.get(g.get("status", ""), EXPIRED)
        if gs == EXPIRED and g.get("reason") == "no_login":
            gs = NOT_LINKED
        out.append({"id": "gmessages", "name": "Google Messages", "status": gs, "reason": str(g.get("reason") or ""),
                    "account": "", "login_methods": ["relink"], "can_logout": False})
    for s in configured_specs():
        out.append(await describe(s))
    return out


# ── login (guided) ──────────────────────────────────────────────────────────
# One login at a time per bridge: opaque flow token -> bridge login process. The bridge's step
# schema (mautrix-go bridgev2): `user_input` (fields), `cookies` (fields + the page to sign in
# to), `display_and_wait` (something to show; poll until done), `complete`.

_flows: Dict[str, Dict[str, Any]] = {}


def reset_flows() -> None:
    _flows.clear()


def _map_error(status_code: int, body: Any) -> BridgeError:
    errcode = str(body.get("errcode") or "") if isinstance(body, dict) else ""
    safe = errcode if _ERRCODE_RE.match(errcode) else ""
    if errcode in ("M_UNKNOWN_TOKEN", "M_MISSING_TOKEN", "M_FORBIDDEN") or status_code in (401, 403):
        log.warning("bridge provisioning refused our secret (errcode=%s)", safe)
        return BridgeError(502, "bridge.auth_failed")
    if errcode == "FI.MAU.BRIDGE.LOGIN_TIMED_OUT":
        return BridgeError(410, "login.timeout")
    if errcode == "FI.MAU.BRIDGE.LOGIN_CANCELLED":
        return BridgeError(410, "login.cancelled")
    if status_code == 404 or errcode == "M_NOT_FOUND":
        return BridgeError(410, "login.expired")
    if 400 <= status_code < 500:
        return BridgeError(400, "login.rejected", safe)
    log.warning("bridge answered %s errcode=%s", status_code, safe)
    return BridgeError(502, "bridge.error")


async def _post(s: Spec, path: str, *, json_body: Optional[Dict[str, Any]] = None, timeout: float = 20.0) -> Dict[str, Any]:
    try:
        r = await http.client().post(_prov(s, path), headers=_headers(s), json=json_body, timeout=timeout)
    except httpx.TimeoutException:
        raise BridgeError(504, "login.pending") from None
    except httpx.HTTPError as e:
        log.warning("%s unreachable (%s)", s.id, type(e).__name__)
        raise BridgeError(502, "bridge.unreachable") from None
    try:
        body = r.json()
    except ValueError:
        body = {}
    if r.status_code >= 400:
        raise _map_error(r.status_code, body)
    return body if isinstance(body, dict) else {}


def _clip(v: Any, n: int) -> str:
    return v.strip()[:n] if isinstance(v, str) else ""


def _normalize(s: Spec, flow: str, resp: Dict[str, Any]) -> Dict[str, Any]:
    typ = str(resp.get("type") or "")
    st = _flows.get(flow, {})
    if typ == "complete":
        _flows.pop(flow, None)
        reset_cache()
        return {"flow": flow, "step": "done"}
    st["step_id"] = str(resp.get("step_id") or "")
    st["step_type"] = typ
    instructions = _clip(resp.get("instructions"), 600)
    if typ == "user_input":
        params = resp.get("user_input") if isinstance(resp.get("user_input"), dict) else {}
        fields = []
        for f in params.get("fields") or []:
            if isinstance(f, dict) and _ID_RE.match(str(f.get("id") or "")):
                fields.append({"id": str(f["id"]), "kind": _clip(f.get("type"), 24) or "text",
                               "label": _clip(f.get("name"), 80), "description": _clip(f.get("description"), 240),
                               "required": f.get("required", True) is not False})
        st["fields"] = fields
        _flows[flow] = st
        return {"flow": flow, "step": "input", "instructions": instructions, "fields": fields}
    if typ == "cookies":
        params = resp.get("cookies") if isinstance(resp.get("cookies"), dict) else {}
        fields = [{"id": str(f["id"]), "required": f.get("required", True) is not False}
                  for f in (params.get("fields") or []) if isinstance(f, dict) and _ID_RE.match(str(f.get("id") or ""))]
        st["fields"] = fields
        _flows[flow] = st
        return {"flow": flow, "step": "cookies", "instructions": instructions,
                "login_url": _clip(params.get("url"), 512), "user_agent": _clip(params.get("user_agent"), 300),
                "wait_url_pattern": _clip(params.get("wait_for_url_pattern"), 300), "fields": fields}
    if typ == "display_and_wait":
        params = resp.get("display_and_wait") if isinstance(resp.get("display_and_wait"), dict) else {}
        kind = _clip(params.get("type"), 16)
        _flows[flow] = st
        # `emoji` and `code` are meant to be read by the owner; anything else (`qr`, ...) is not supported.
        data = _clip(params.get("data"), 200) if kind in ("emoji", "code") else ""
        if kind in ("emoji", "code", "nothing"):
            return {"flow": flow, "step": "wait", "display": kind, "data": data, "instructions": instructions}
    _flows.pop(flow, None)
    raise BridgeError(502, "login.unsupported_step")


def _state(flow: str, bridge_id: str) -> Tuple[Spec, Dict[str, Any]]:
    s = spec(bridge_id)
    st = _flows.get(flow)
    if not st or st.get("bridge") != s.id or not st.get("pid"):
        raise BridgeError(404, "login.unknown_flow")
    return s, st


async def start_login(bridge_id: str, method: str) -> Dict[str, Any]:
    s = spec(bridge_id)
    if method not in methods(s):
        raise BridgeError(422, "login.unknown_method")
    who = await whoami(s)
    if who is None:
        raise BridgeError(502, "bridge.unreachable")
    override = ""
    for lg in who.get("logins") or []:
        if isinstance(lg, dict):
            event, _e, action = _state_of(lg)
            if event in _NEEDS_RELOGIN or action == "RELOGIN":
                override = str(lg.get("id") or "")
                break
    for old, st in list(_flows.items()):       # one at a time: a new start abandons the previous process
        if st.get("bridge") == s.id:
            await cancel(bridge_id, old)
    q = _uq() + (f"&login_id={quote(override, safe='')}" if override else "")
    resp = await _post(s, f"login/start/{quote(s.flows[method], safe='')}?{q}")
    flow = secrets.token_urlsafe(12)
    _flows[flow] = {"bridge": s.id, "pid": str(resp.get("login_id") or "")}
    return _normalize(s, flow, resp)


def _filter_values(st: Dict[str, Any], values: Dict[str, Any]) -> Dict[str, str]:
    """Only the fields the bridge declared for this step, as strings. Names only in errors."""
    declared = {f["id"]: f.get("required", True) for f in st.get("fields") or []}
    chosen: Dict[str, str] = {}
    for k, v in values.items():
        if k in declared and isinstance(v, str) and v != "":
            if len(v) > MAX_VALUE:
                raise BridgeError(413, "login.value_too_large")
            chosen[k] = v
    missing = [k for k, req in declared.items() if req and k not in chosen]
    if missing:
        raise BridgeError(422, "login.fields_missing", "missing: " + ",".join(missing))
    return chosen


def parse_cookies(text: str) -> Dict[str, str]:
    try:
        return gmessages_bridge.parse_cookies(text)
    except gmessages_bridge.RelinkError:
        raise BridgeError(422, "login.cookies_unreadable") from None


async def submit(bridge_id: str, flow: str, values: Dict[str, Any]) -> Dict[str, Any]:
    s, st = _state(flow, bridge_id)
    if st.get("step_type") not in ("user_input", "cookies"):
        raise BridgeError(409, "login.wrong_step")
    chosen = _filter_values(st, values)
    resp = await _post(s, f"login/step/{quote(st['pid'], safe='')}/{quote(st['step_id'], safe='')}/{st['step_type']}?{_uq()}",
                       json_body=chosen, timeout=60.0)
    return _normalize(s, flow, resp)


async def wait(bridge_id: str, flow: str) -> Dict[str, Any]:
    """Long poll: the owner approves on the phone / in the Instagram app. `pending` = ask again."""
    s, st = _state(flow, bridge_id)
    if st.get("step_type") != "display_and_wait":
        raise BridgeError(409, "login.wrong_step")
    try:
        resp = await _post(s, f"login/step/{quote(st['pid'], safe='')}/{quote(st['step_id'], safe='')}/display_and_wait?{_uq()}",
                           timeout=_WAIT_S)
    except BridgeError as e:
        if e.code == "login.pending":
            return {"flow": flow, "step": "pending"}
        _flows.pop(flow, None)
        raise
    return _normalize(s, flow, resp)


async def cancel(bridge_id: str, flow: str) -> None:
    st = _flows.get(flow)
    if not st or st.get("bridge") != bridge_id:
        return
    _flows.pop(flow, None)
    if st.get("pid") and bridge_id in SPECS and configured(SPECS[bridge_id]):
        s = SPECS[bridge_id]
        try:
            await http.client().post(_prov(s, f"login/cancel/{quote(st['pid'], safe='')}?{_uq()}"), headers=_headers(s), timeout=8.0)
        except httpx.HTTPError:
            pass
    reset_cache()


async def logout(bridge_id: str) -> Dict[str, Any]:
    """Unlink the owner's account(s) on this bridge. Idempotent: no login = already done."""
    s = spec(bridge_id)
    who = await whoami(s)
    if who is None:
        raise BridgeError(502, "bridge.unreachable")
    n = 0
    for lg in who.get("logins") or []:
        lid = str(lg.get("id") or "") if isinstance(lg, dict) else ""
        if lid:
            await _post(s, f"logout/{quote(lid, safe='')}?{_uq()}", timeout=30.0)
            n += 1
    reset_cache()
    return {"ok": True, "unlinked": n}
