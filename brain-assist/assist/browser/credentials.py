# SPDX-License-Identifier: MPL-2.0
"""Credential hand-off, brain-assist's half: a BLIND relay (SPEC §232).

What this module is, and is not:

- The tool `credentials_for_page()` takes NO arguments (it never reads `args`): the page is
  whatever the browser is on, the origin comes from the browser service's own URL and is
  signed there. The model gets one of a closed set of constants, never a value, an item, a
  user name or a page text.
- The approval (kind `credential`) shows the origin READ FROM THE SIGNED BLOB, a screenshot
  and fixed texts. It is never automatic and never rememberable (`approval_policy.NEVER_KINDS`,
  `approvals.record_auto`, `create_custom`), and the generic «Approve» endpoint refuses it.
- The person's device answers with a SEALED envelope on `POST /v1/app/credentials/{id}/envelope`
  (the approval IS that post). This module stores the envelope bytes IN MEMORY, forwards them to
  the browser service as opaque JSON and forgets them. It holds no key: it cannot open, forge,
  replace or tell apart an envelope. The checks that matter (the device's signature, the exact
  origin, single use, expiry) are the browser service's, not ours: a compromised brain-assist can
  deny or delay, not read or substitute.
- Refused on every turn nobody is watching: WhatsApp, proactive, schedules, mail, the automatic
  continuation of a turn (see `_interactive`).
- Behind `CREDENTIAL_HANDOFF` (default OFF), here and in the browser service.
"""
from __future__ import annotations

import asyncio
import hmac
import json
import logging
import math
import os
import re
import time
from collections import defaultdict, deque
from typing import Any, Deque, Dict, List, Optional, Tuple

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict, Field

from .. import approval_policy, approvals
from ..auth import Principal, require_principal
from ..errors import ApiError
from ..tool_core import ServerTool, ToolContext, register, report
from . import client, state
from .client import BrowserError
from .texts import t

log = logging.getLogger("brain-assist.credentials")

KIND = "credential"
SOURCE = "browser"
RESULTS = ("logged_in", "failed", "needs_2fa", "blocked_origin")
TTL_S = 120.0
INTERACTIVE = approval_policy.INTERACTIVE_CHANNELS      # one list with the approval policy (V4-H1); no "" in it


def enabled() -> bool:
    return os.getenv("CREDENTIAL_HANDOFF", "").strip().lower() in ("1", "true", "yes", "on")


# What the model may read: THIS closed set and nothing else (a test pins every return of the tool).
TXT_OFF = "credentials_for_page: not available on this server. Nothing was done."
TXT_CHANNEL = ("credentials_for_page: signing in with a saved login needs the owner's own device and is not "
               "available here. Nothing was done; ask the user to open the ERI app, or to log in themselves "
               "in the live view (browser_login).")
TXT_NO_PAGE = "credentials_for_page: no browser page is open. Nothing was done; open the login page first."
TXT_BLOCKED = ("credentials_for_page: blocked_origin. This page is not a site the owner allowed for saved logins "
               "(or it is a payment page). Nothing was done and no request was made; do not retry. Tell the user.")
TXT_WAITING = ("credentials_for_page: the owner was asked to unlock a login for this page on their phone. NOTHING "
               "has been done yet; it expires in 2 minutes. When they approve, the sign-in is done by the browser "
               "itself and you get one of: logged_in, failed, needs_2fa, blocked_origin. You will never see the "
               "credentials. Tell the user in one sentence that it waits for their phone; do not repeat the request.")
TXT_DUPLICATE = ("credentials_for_page: a request for this page is already waiting on the owner's phone. Nothing "
                 "was done; do not repeat it.")
TXT_RECENT = ("credentials_for_page: the owner denied or let expire a request in the last 30 minutes. Nothing was "
              "done and no new request was made: say so in one sentence.")
TXT_LIMIT = "credentials_for_page: too many requests are waiting. Nothing was done."
TXT_UNDELIVERED = ("credentials_for_page: the request could not reach the owner's phone, so it was cancelled. "
                   "Nothing was done: say so.")
TXT_FAILED = "credentials_for_page: failed. Nothing was done."
TXT_MODEL = frozenset({TXT_OFF, TXT_CHANNEL, TXT_NO_PAGE, TXT_BLOCKED, TXT_WAITING, TXT_DUPLICATE, TXT_RECENT,
                       TXT_LIMIT, TXT_UNDELIVERED, TXT_FAILED})
OUTCOME_MODEL = {
    "logged_in": "Sign-in result: logged_in. Read the page again to continue.",
    "failed": "Sign-in result: failed. Nothing more can be done with a saved login here; tell the user.",
    "needs_2fa": "Sign-in result: needs_2fa. The site asks for a further step; call credentials_for_page again "
                 "only if the user wants to continue, otherwise tell them.",
    "blocked_origin": "Sign-in result: blocked_origin. The page was not the approved site. Nothing was sent.",
}


def _interactive(ctx: ToolContext) -> bool:
    """A person is watching this very turn, in an app or the web chat. Not WhatsApp, not a
    proactive/scheduled/mail run, not the automatic continuation after an approval."""
    ch = ctx.channel or {}
    if ch.get("auto_resume"):
        return False
    if str(ch.get("client") or "").lower() in ("whatsapp", "mail", "schedule", "proactive"):
        return False
    name = str(ch.get("channel") or "").strip().lower()
    if name:
        return name in INTERACTIVE
    # The owner's app/web chat names no channel, only its client; a caller that names neither is not interactive.
    client = str(ch.get("client") or getattr(ctx.session, "client", "") or "").strip().lower()
    return client in approval_policy.INTERACTIVE_CLIENTS


def blob_fields(blob_b64: str) -> Dict[str, Any]:
    raw = _b64d(blob_b64)
    d = json.loads(raw)
    if not isinstance(d, dict):
        raise ValueError("blob")
    return d


def _b64d(text: str) -> bytes:
    import base64
    if not isinstance(text, str) or not text or len(text) > 4096 or not re.fullmatch(r"[A-Za-z0-9_-]+", text):
        raise ValueError("encoding")
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


# ── the tool ────────────────────────────────────────────────────────────────

async def credentials_for_page(ctx: ToolContext, args: Dict[str, Any]) -> str:
    """No argument is read, whatever the model sends (a URL, an item, a field)."""
    if not enabled() or not client.enabled():
        return TXT_OFF
    if not _interactive(ctx):
        report(source=SOURCE, err="credential.channel")
        return TXT_CHANNEL
    p = ctx.principal
    if p is None or p.unrestricted:
        return TXT_CHANNEL
    from .. import spaces
    if spaces.space_id(p) is not None:
        return TXT_CHANNEL
    tab = state.current(ctx)
    if tab is None:
        return TXT_NO_PAGE
    try:
        r = await client.call("POST", f"/sessions/{tab.bsid}/credentials/request", tab.owner, {})
    except BrowserError as e:
        report(source=SOURCE, err=f"credential.{e.code}")
        return TXT_OFF if e.code == "credential_off" else TXT_FAILED
    if r.get("result") == "blocked_origin":
        return TXT_BLOCKED
    try:
        fields = blob_fields(str(r["blob"]))
        origin = str(fields["origin"])
        rid = str(fields["request_id"])
        if (origin != r.get("origin") or rid != r.get("request_id")
                or not re.fullmatch(r"https?://[a-z0-9.:-]{1,260}", origin) or not re.fullmatch(r"[0-9a-f]{32}", rid)):
            return TXT_FAILED
        page = str(fields["page"])
        exp = float(fields["expires"])
        if not math.isfinite(exp) or not page.startswith(origin + "/") or len(page) > 260 or r.get("page") != page:
            return TXT_FAILED
    except (KeyError, ValueError, TypeError):
        return TXT_FAILED
    try:
        shot = await client.image(tab.bsid, tab.owner, quality=60, audience="person")
    except BrowserError:
        shot = None
    origin_ctx = approvals.origin(ctx)
    agent = origin_ctx.get("agent") or approvals.assistant_name(p.user_id)
    mins = max(1, round(min(TTL_S, max(0.0, exp - time.time())) / 60))
    payload = {"bsid": tab.bsid, "request_id": rid, "blob": r["blob"], "sig": r.get("sig"),
               "agent_kid": r.get("agent_kid"), "origin": origin, "page": page, "expires": exp,
               "conversation_id": tab.conversation_id}
    host = origin.split("://", 1)[1]
    try:
        res = await approvals.create_custom(
            p, {**(ctx.channel or {}), **origin_ctx}, getattr(ctx.session, "id", None), KIND, "credential",
            host[:120], t("cred_label", origin=page)[:200], payload,
            t("cred_title", agent=agent), t("cred_body", origin=page, mins=mins), SOURCE,
            params={"sito": origin, "pagina": page}, expires_in=TTL_S, image=shot, remember="")
    except ValueError:
        return TXT_OFF
    st = res["status"]
    report(source=SOURCE, err=None if st == "created" else f"credential.approval_{st}")
    return {"created": TXT_WAITING, "duplicate": TXT_DUPLICATE, "recently_refused": TXT_RECENT,
            "too_many": TXT_LIMIT, "undelivered": TXT_UNDELIVERED}.get(st, TXT_FAILED)


# ── the envelope in flight: memory only ─────────────────────────────────────

_ENVELOPES: Dict[str, Tuple[Dict[str, Any], float]] = {}


def _park(aid: str, env: Dict[str, Any], expires: float) -> bool:
    """False if one is already parked for this request (the first post wins, no overwrite)."""
    now = time.time()
    for k in [k for k, (_, e) in _ENVELOPES.items() if e < now]:
        _ENVELOPES.pop(k, None)
    if aid in _ENVELOPES:
        return False
    _ENVELOPES[aid] = (env, expires)
    return True


async def execute_approved(row: Dict[str, Any]) -> Tuple[bool, str, str]:
    """Executor of kind `credential`: forward the parked envelope to the browser service, which
    verifies and opens it, and turn its one-word answer into fixed texts."""
    p = json.loads(row.get("payload") or "{}")
    origin = str(p.get("origin") or "?")
    parked = _ENVELOPES.pop(row["id"], None)
    result = "failed"
    if parked is not None and parked[1] >= time.time() - 5:
        tab = state.find(row["owner"], str(p.get("bsid") or ""))
        if tab is not None:
            try:
                r = await client.call("POST", f"/sessions/{tab.bsid}/credentials/fill", row["owner"],
                                      {"request_id": p.get("request_id"), "envelope": parked[0]}, timeout=60)
                got = str(r.get("result") or "")
                result = got if got in RESULTS else "failed"
            except BrowserError as e:
                report(source=SOURCE, err=f"credential.{e.code}")
                result = "failed"
    parked = None
    if result in ("logged_in", "needs_2fa"):
        tab = state.find(row["owner"], str(p.get("bsid") or ""))
        if tab is not None:
            tab.rules.clear()                 # D3: nothing «allowed for this session» before survives a sign-in
    title = t(f"cred_{result}", origin=origin)
    return result == "logged_in", title, OUTCOME_MODEL[result]


async def _denied(row: Dict[str, Any]) -> None:
    _ENVELOPES.pop(row["id"], None)


approvals.register_executor(KIND, execute_approved)
approvals.register_deny_handler(KIND, _denied)


# ── the relay for the person's device ───────────────────────────────────────

router = APIRouter(prefix="/v1/app/credentials")

_WINDOWS: Dict[Tuple[str, str], Deque[float]] = defaultdict(deque)


def _limit(p: Principal, what: str, n: int, per_s: float) -> None:
    now = time.time()
    q = _WINDOWS[(p.token_name, what)]
    while q and q[0] < now - per_s:
        q.popleft()
    if len(q) >= n:
        raise ApiError(429, "credentials.rate", "too many requests")
    q.append(now)


def _gate(p: Principal) -> Principal:
    if not enabled():
        raise ApiError(404, "credentials.off", "not available")
    pp = approvals._as_person(p)
    if pp is None or pp.unrestricted or not approvals.can_approve(pp) or approvals.web_approver(pp):
        raise ApiError(403, "credentials.forbidden", "only the owner's phone can answer a credential request")
    return pp


def _row(aid: str, p: Principal) -> Dict[str, Any]:
    if not approvals.ID_RX.match(aid or ""):
        raise ApiError(404, "credentials.not_found", "request not found")
    r = approvals.get(aid)
    if r is None or r.get("kind") != KIND or not approvals.mine(r, p):
        raise ApiError(404, "credentials.not_found", "request not found")
    return r


def _view(r: Dict[str, Any]) -> Dict[str, Any]:
    pl = json.loads(r.get("payload") or "{}")
    return {"id": r["id"], "nonce": r["nonce"], "request_id": pl.get("request_id"), "blob": pl.get("blob"),
            "sig": pl.get("sig"), "agent_kid": pl.get("agent_kid"), "origin_hint": pl.get("origin"),
            "created": r["created"], "expires": min(float(r["expires"]), float(pl.get("expires") or r["expires"])),
            "conversation_id": r.get("conversation_id")}


@router.get("/pending")
async def pending(p: Principal = Depends(require_principal)):
    pp = _gate(p)
    _limit(p, "get", 30, 60.0)
    now = time.time()
    rows = [r for r in approvals._rows("SELECT * FROM approvals WHERE kind=? AND status='pending' AND expires>? "
                                       "ORDER BY created DESC LIMIT 5", (KIND, now)) if approvals.mine(r, pp)]
    return {"results": [_view(r) for r in rows]}


@router.get("/{aid}")
async def one(aid: str, p: Principal = Depends(require_principal)):
    pp = _gate(p)
    _limit(p, "get", 30, 60.0)
    r = _row(aid, pp)
    if r["status"] != "pending" or time.time() > r["expires"]:
        raise ApiError(410, "credentials.gone", "request is not pending")
    return _view(r)


class Envelope(BaseModel):
    model_config = ConfigDict(extra="forbid")
    v: int = Field(ge=1, le=1)
    request_id: str = Field(min_length=32, max_length=32, pattern=r"^[0-9a-f]{32}$")
    kid: str = Field(min_length=1, max_length=64, pattern=r"^[0-9a-f]{1,64}$")
    sealed: str = Field(min_length=40, max_length=4096, pattern=r"^[A-Za-z0-9_-]+$")
    sig: str = Field(min_length=40, max_length=512, pattern=r"^[A-Za-z0-9_-]+$")


class EnvelopeIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    nonce: str = Field(min_length=32, max_length=32)
    envelope: Envelope


@router.post("/{aid}/envelope")
async def post_envelope(aid: str, req: EnvelopeIn, p: Principal = Depends(require_principal)):
    """The approval. Relays the bytes; looks at nothing inside."""
    pp = _gate(p)
    _limit(p, "post", 6, 600.0)
    r = _row(aid, pp)
    pl = json.loads(r.get("payload") or "{}")
    if not hmac.compare_digest(str(r["nonce"]).encode(), str(req.nonce).encode()):
        bad = int(r.get("bad_nonce") or 0) + 1
        if bad >= approvals.MAX_BAD_NONCE and r["status"] == "pending":
            approvals._write("UPDATE approvals SET bad_nonce=?, status='cancelled', result=? WHERE id=?",
                             (bad, "wrong nonce too many times", aid))
            _ENVELOPES.pop(aid, None)
        else:
            approvals._write("UPDATE approvals SET bad_nonce=? WHERE id=?", (bad, aid))
        raise ApiError(403, "credentials.nonce", "wrong nonce")
    if req.envelope.request_id != pl.get("request_id"):
        raise ApiError(422, "credentials.request", "the envelope is for another request")
    now = time.time()
    hard = min(float(r["expires"]), float(pl.get("expires") or r["expires"]))
    if r["status"] != "pending" or now > hard:
        if r["status"] == "pending":
            approvals._write("UPDATE approvals SET status='expired' WHERE id=? AND status='pending'", (aid,))
        raise ApiError(410, "credentials.gone", "request is not pending")
    # park BEFORE the transition: the executor starts the moment the row says approved
    if not _park(aid, req.envelope.model_dump(), hard):
        raise ApiError(409, "credentials.decided", "request already decided")
    n = approvals._write("UPDATE approvals SET status='approved', decided_at=?, decided_by=? "
                         "WHERE id=? AND status='pending' AND expires>=?", (now, p.token_name, aid, now))
    if n != 1:                                            # SINGLE USE: the row was decided meanwhile
        _ENVELOPES.pop(aid, None)
        raise ApiError(409, "credentials.decided", "request already decided")
    # audit: who, which origin, when (the approvals row); never a value, a length or a hash of one
    log.info("CREDENTIAL %s approved by %s for %s", aid, p.token_name, pl.get("origin"))
    task = asyncio.create_task(approvals.execute(aid))
    approvals._TASKS.add(task)
    task.add_done_callback(approvals._TASKS.discard)
    return {"ok": True, "status": "approved"}


# ── registration ────────────────────────────────────────────────────────────

register(ServerTool(
    name="credentials_for_page",
    description=("Sign in on the page the browser is on, with a login the owner holds in their password vault. "
                 "Takes NO arguments: you name no site, item or field. The owner approves and unlocks on their "
                 "phone; the browser fills and submits itself; you only learn logged_in, failed, needs_2fa or "
                 "blocked_origin and never see a credential."),
    parameters={"type": "object", "properties": {}, "required": []},
    handler=credentials_for_page, timeout_s=30, source=SOURCE,
    allow=lambda _p: enabled() and client.enabled(), max_chars=1200, ability="",
    idempotency="none"))
