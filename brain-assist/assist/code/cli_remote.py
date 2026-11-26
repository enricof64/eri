"""Remote control of the `eri` CLI, phase 1 (SPEC §580; design `_plans/cli-remote-control-20261126.md`).

A person signed in to the web with the identity provider may type ONE message to a
terminal session of their own machine; the machine runs it as a READ-ONLY turn. Nothing
here runs a command: approvals and anything that acts come in a later phase.

Channel separation is the point of this module:
  * the sender is a browser with a real login (`web_login`, the rule of `approvals.web_approver`: `web:<owner>` +
    `identity_source == "oidc"`). Never `lan:`, never a bearer token (phone, app, CLI,
    agent), never an unrestricted token;
  * these are plain REST routes. They are NOT tools, and no orchestrator, agent, internal
    route or chat-completions path imports this module (tests/test_cli_remote.py checks it);
  * the payload has no mode field, no command field: only text, capped, and refused when it
    still matches a secret pattern;
  * the machine side is outbound only (long-poll), bound to a machine secret that is shown
    once and revocable; a message is never queued for later (short TTL, 409 when the machine
    is not polling).

Off unless `CODE_CLI_REMOTE=1` AND `CODE_CLI_SYNC=1` (without the mirror there is nothing to watch).
"""
from __future__ import annotations

import asyncio
import hashlib
import hmac
import os
import re
import secrets
import time
from collections import defaultdict, deque
from typing import Any, Deque, Dict, List, Optional

from fastapi import APIRouter, Depends, Header, Query
from pydantic import BaseModel, Field

from ..auth import Principal, require_principal
from ..errors import ApiError
from . import cli_sync
from . import service as svc

router = APIRouter()

MAX_TEXT = 4000
POLL_MAX_WAIT = 25
ONLINE_S = 45                    # a machine is online while its last poll is newer than this
SEND_PER_MIN = 10                # per person
POLL_PER_MIN = 60                # per machine
MAX_QUEUED = 3                   # per machine
AUDIT_KEEP = 2000                # rows per person

_sends: Dict[str, Deque[float]] = defaultdict(deque)
_polls: Dict[str, Deque[float]] = defaultdict(deque)


def enabled() -> bool:
    return (os.environ.get("CODE_CLI_REMOTE", "") in ("1", "true", "yes")) and cli_sync.enabled()


def ttl_s() -> int:
    try:
        return max(10, min(300, int(os.environ.get("CODE_CLI_REMOTE_TTL", "60"))))
    except ValueError:
        return 60


def reset() -> None:
    _sends.clear()
    _polls.clear()


_SCHEMA = """
CREATE TABLE IF NOT EXISTS cli_machines (
  id TEXT PRIMARY KEY, owner TEXT NOT NULL, token_name TEXT NOT NULL, name TEXT, created REAL NOT NULL,
  last_seen REAL, armed INTEGER NOT NULL DEFAULT 0, secret_hash TEXT, revoked_at REAL,
  live_sid TEXT, live_session TEXT, UNIQUE(owner, token_name));
CREATE TABLE IF NOT EXISTS cli_remote_inbox (
  id TEXT PRIMARY KEY, owner TEXT NOT NULL, machine_id TEXT NOT NULL, session TEXT NOT NULL, sid TEXT NOT NULL,
  text TEXT NOT NULL, nonce TEXT NOT NULL, ts REAL NOT NULL, expires REAL NOT NULL,
  status TEXT NOT NULL, status_ts REAL, why TEXT, UNIQUE(machine_id, nonce));
CREATE INDEX IF NOT EXISTS cli_remote_inbox_m ON cli_remote_inbox(machine_id, status);
CREATE TABLE IF NOT EXISTS cli_remote_audit (
  n INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL NOT NULL, owner TEXT NOT NULL, actor TEXT, machine_id TEXT,
  session TEXT, action TEXT NOT NULL, detail TEXT);
"""


def _q(sql: str, args: tuple = ()) -> List[Dict[str, Any]]:
    c = cli_sync._db()
    try:
        c.executescript(_SCHEMA)
        with c:
            return [dict(r) for r in c.execute(sql, args).fetchall()]
    finally:
        c.close()


def _exec(sql: str, args: tuple = ()) -> int:
    c = cli_sync._db()
    try:
        c.executescript(_SCHEMA)
        with c:
            return c.execute(sql, args).rowcount
    finally:
        c.close()


def _audit(owner: str, actor: str, action: str, machine: str = "", session: str = "", detail: str = "") -> None:
    """One row per event. NEVER the text of a message: only its length and ids."""
    _exec("INSERT INTO cli_remote_audit (ts, owner, actor, machine_id, session, action, detail) VALUES (?,?,?,?,?,?,?)",
          (time.time(), owner, actor[:80], machine, session, action, detail[:200]))
    _exec("DELETE FROM cli_remote_audit WHERE owner=? AND n NOT IN "
          "(SELECT n FROM cli_remote_audit WHERE owner=? ORDER BY n DESC LIMIT ?)", (owner, owner, AUDIT_KEEP))


# ── who ──────────────────────────────────────────────────────────────────────

_CLI_NAME = re.compile(r"^(eri-cli-[a-z0-9_.-]+-.+|app-[a-z0-9_.-]+-eri-cli-.+)$")


def _on() -> None:
    if not enabled():
        raise ApiError(404, "cli_remote.disabled", "remote control of the CLI is not enabled on this server")


def _owner_client(p: Principal) -> None:
    """Read side: any client of the owner that may use ERI Code, personal space only."""
    _on()
    if getattr(p, "space", None) is not None:
        raise ApiError(409, "cli_sync.personal_only", "CLI remote control is available in the personal space only")
    svc.require_code(p)


def web_login(p: Principal) -> bool:
    """The owner's browser with a real login: `web:<owner>` + `identity_source == "oidc"` (the rule of
    `approvals.web_approver`, SPEC §26.3, without its OPS_OWNERS list: who may use ERI Code is `require_code`'s call).
    Never `lan:`, never a bearer token, never an unrestricted principal."""
    return (not p.unrestricted and p.token_name == f"web:{p.user_id}"
            and getattr(p, "identity_source", "") == "oidc")


def _web_sender(p: Principal) -> None:
    """The ONLY surface that may write to a machine: the owner's browser with a real login."""
    _owner_client(p)
    if not web_login(p):
        raise ApiError(403, "remote.web_only",
                       "only a signed-in browser (identity provider login) may send a message to a machine")


def _machine_token(p: Principal) -> str:
    """The machine of a CLI call: the token's name, and only a CLI-kind name (a phone token is not a machine)."""
    _on()
    if getattr(p, "space", None) is not None:
        raise ApiError(409, "cli_sync.personal_only", "CLI remote control is available in the personal space only")
    svc.require_code(p)
    name = (p.token_name or "").strip().lower()
    if not _CLI_NAME.match(name) or name.startswith(("web:", "lan:")) or p.unrestricted:
        raise ApiError(403, "remote.not_a_machine", "this client is not an eri CLI login")
    return p.token_name.strip()


def _hash(secret: str) -> str:
    return hashlib.sha256(secret.encode()).hexdigest()


def _mid(owner: str, token_name: str) -> str:
    return "m_" + hashlib.sha256(f"{owner}\0{token_name}".encode()).hexdigest()[:20]


def _machine_auth(p: Principal, secret: str, count: bool = False) -> Dict[str, Any]:
    token_name = _machine_token(p)
    rows = _q("SELECT * FROM cli_machines WHERE owner=? AND token_name=?", (p.user_id, token_name))
    m = rows[0] if rows else None
    if not m or m["revoked_at"] or not m["armed"] or not m["secret_hash"]:
        raise ApiError(403, "remote.revoked", "this machine is not armed for remote control")
    if not secret or not hmac.compare_digest(_hash(secret), m["secret_hash"]):
        raise ApiError(403, "remote.revoked", "this machine is not armed for remote control")
    if count:
        now = time.monotonic()
        q = _polls[m["id"]]
        while q and now - q[0] > 60:
            q.popleft()
        if len(q) >= POLL_PER_MIN:
            raise ApiError(429, "remote.rate", "polling too fast")
        q.append(now)
    return m


def _online(m: Dict[str, Any], now: Optional[float] = None) -> bool:
    now = now or time.time()
    return bool(m["armed"] and not m["revoked_at"] and m["last_seen"] and now - m["last_seen"] < ONLINE_S)


def _public(m: Dict[str, Any]) -> Dict[str, Any]:
    return {"id": m["id"], "name": m["name"] or "", "armed": bool(m["armed"]), "revoked": bool(m["revoked_at"]),
            "online": _online(m), "last_seen": m["last_seen"], "session": m["live_session"] or "",
            "read_only": True}


def _own_machine(mid: str, p: Principal) -> Dict[str, Any]:
    rows = _q("SELECT * FROM cli_machines WHERE id=? AND owner=?", (mid, p.user_id))
    if not rows:
        raise ApiError(404, "remote.not_found", "machine not found")
    return rows[0]


# ── machine side (outbound only) ─────────────────────────────────────────────

class ArmIn(BaseModel):
    name: str = Field(default="", max_length=80)


class AckIn(BaseModel):
    status: str = Field(pattern=r"^(accepted|refused|done)$")
    why: str = Field(default="", max_length=120, pattern=r"^[A-Za-z0-9 ._:-]*$")


@router.get("/v1/code/cli/remote/config")
async def remote_config(p: Principal = Depends(require_principal)):
    if not enabled():
        return {"enabled": False}
    _owner_client(p)
    return {"enabled": True, "ttl_s": ttl_s(), "max_text": MAX_TEXT, "poll_max_wait_s": POLL_MAX_WAIT,
            "web_sender": web_login(p)}


@router.post("/v1/code/cli/remote/arm")
async def arm(body: ArmIn, p: Principal = Depends(require_principal)):
    """The CLI asks for remote control, after the person typed `eri remote enable` on the machine.
    Returns a machine secret, shown ONCE. A second arm rotates it (the first connection is thrown out)."""
    token_name = _machine_token(p)
    name = (body.name or token_name)[:80]
    if cli_sync._leaks(name):
        raise ApiError(422, "cli_sync.secret", "machine name still contains a secret pattern")
    mid = _mid(p.user_id, token_name)
    rows = _q("SELECT * FROM cli_machines WHERE id=?", (mid,))
    if rows and rows[0]["revoked_at"]:
        raise ApiError(403, "remote.revoked", "this machine was revoked: allow it again from the web page")
    secret = "ecm1." + secrets.token_urlsafe(32)
    now = time.time()
    if rows:
        _exec("UPDATE cli_machines SET name=?, armed=1, secret_hash=?, last_seen=? WHERE id=?", (name, _hash(secret), now, mid))
    else:
        _exec("INSERT INTO cli_machines (id, owner, token_name, name, created, last_seen, armed, secret_hash) VALUES (?,?,?,?,?,?,1,?)",
              (mid, p.user_id, token_name, name, now, now, _hash(secret)))
    _audit(p.user_id, token_name, "arm", mid)
    return {"machine_id": mid, "secret": secret}


@router.post("/v1/code/cli/remote/disarm")
async def disarm(p: Principal = Depends(require_principal), x_eri_machine: str = Header(default="")):
    m = _machine_auth(p, x_eri_machine)
    _exec("UPDATE cli_machines SET armed=0, secret_hash=NULL, live_sid=NULL, live_session=NULL WHERE id=?", (m["id"],))
    _exec("UPDATE cli_remote_inbox SET status='expired', status_ts=? WHERE machine_id=? AND status IN ('queued','delivered')",
          (time.time(), m["id"]))
    _audit(p.user_id, m["token_name"], "disarm", m["id"])
    return {"armed": False}


@router.get("/v1/code/cli/remote/poll")
async def poll(sid: str = Query("", max_length=80), wait: int = Query(20, ge=0, le=POLL_MAX_WAIT),
               p: Principal = Depends(require_principal), x_eri_machine: str = Header(default="")):
    """Heartbeat plus wait for a message. The machine says which session is live (`sid`); it is the only one
    a message may name. A message is handed out ONCE (`queued -> delivered`, atomic)."""
    m = _machine_auth(p, x_eri_machine, count=True)
    if sid and not cli_sync._SID_RE.match(sid):
        raise ApiError(422, "cli_sync.sid", "invalid session id")
    store_id = cli_sync._store_id(p.user_id, m["token_name"], sid) if sid else None
    _exec("UPDATE cli_machines SET last_seen=?, live_sid=?, live_session=? WHERE id=?", (time.time(), sid or None, store_id, m["id"]))
    deadline = time.monotonic() + wait
    while True:
        now = time.time()
        _exec("UPDATE cli_remote_inbox SET status='expired', status_ts=? WHERE machine_id=? AND status='queued' AND expires<?",
              (now, m["id"], now))
        out: List[Dict[str, Any]] = []
        if store_id:
            for r in _q("SELECT * FROM cli_remote_inbox WHERE machine_id=? AND status='queued' AND session=? ORDER BY ts LIMIT 1",
                        (m["id"], store_id)):
                if _exec("UPDATE cli_remote_inbox SET status='delivered', status_ts=? WHERE id=? AND status='queued'", (now, r["id"])):
                    out.append({"id": r["id"], "session": r["sid"], "text": r["text"]})
                    _audit(p.user_id, m["token_name"], "deliver", m["id"], r["session"], f"len={len(r['text'])}")
        if out or time.monotonic() >= deadline:
            rev = _q("SELECT revoked_at, armed FROM cli_machines WHERE id=?", (m["id"],))
            if rev and (rev[0]["revoked_at"] or not rev[0]["armed"]):
                raise ApiError(403, "remote.revoked", "this machine is not armed for remote control")
            return {"messages": out}
        await asyncio.sleep(1)
        rev = _q("SELECT revoked_at, armed FROM cli_machines WHERE id=?", (m["id"],))
        if not rev or rev[0]["revoked_at"] or not rev[0]["armed"]:
            raise ApiError(403, "remote.revoked", "this machine is not armed for remote control")


@router.post("/v1/code/cli/remote/messages/{mid}/ack")
async def ack(mid: str, body: AckIn, p: Principal = Depends(require_principal), x_eri_machine: str = Header(default="")):
    m = _machine_auth(p, x_eri_machine)
    if not re.match(r"^r_[0-9a-f]{20}$", mid):
        raise ApiError(404, "remote.not_found", "message not found")
    n = _exec("UPDATE cli_remote_inbox SET status=?, status_ts=?, why=? WHERE id=? AND machine_id=? AND status IN ('delivered','accepted')",
              (body.status, time.time(), body.why, mid, m["id"]))
    if not n:
        raise ApiError(404, "remote.not_found", "message not found")
    _audit(p.user_id, m["token_name"], f"ack:{body.status}", m["id"], "", body.why)
    return {"ok": True}


# ── web side ─────────────────────────────────────────────────────────────────

class MessageIn(BaseModel):
    # NO mode, NO command, NO tool: only the text a person typed, for the machine's live session
    model_config = {"extra": "forbid"}
    session: str = Field(max_length=40, pattern=r"^cli-[0-9a-f]{24}$")
    text: str = Field(min_length=1, max_length=MAX_TEXT)
    nonce: str = Field(min_length=8, max_length=64, pattern=r"^[A-Za-z0-9._-]+$")


_CTRL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


@router.get("/v1/code/cli/remote/machines")
async def machines(p: Principal = Depends(require_principal)):
    _owner_client(p)
    rows = _q("SELECT * FROM cli_machines WHERE owner=? ORDER BY last_seen DESC", (p.user_id,))
    return {"results": [_public(m) for m in rows]}


@router.post("/v1/code/cli/remote/machines/{mid}/revoke")
async def revoke(mid: str, p: Principal = Depends(require_principal)):
    _web_sender(p)
    m = _own_machine(mid, p)
    _exec("UPDATE cli_machines SET revoked_at=?, armed=0, secret_hash=NULL, live_sid=NULL, live_session=NULL WHERE id=?",
          (time.time(), m["id"]))
    _exec("UPDATE cli_remote_inbox SET status='expired', status_ts=? WHERE machine_id=? AND status IN ('queued','delivered')",
          (time.time(), m["id"]))
    _audit(p.user_id, p.token_name, "revoke", m["id"])
    return {"revoked": True}


@router.post("/v1/code/cli/remote/machines/{mid}/restore")
async def restore(mid: str, p: Principal = Depends(require_principal)):
    """Lets the machine arm itself again; it does NOT arm it: only `eri remote enable` on the machine does."""
    _web_sender(p)
    m = _own_machine(mid, p)
    _exec("UPDATE cli_machines SET revoked_at=NULL WHERE id=?", (m["id"],))
    _audit(p.user_id, p.token_name, "restore", m["id"])
    return {"revoked": False}


@router.post("/v1/code/cli/remote/machines/{mid}/message")
async def send_message(mid: str, body: MessageIn, p: Principal = Depends(require_principal)):
    _web_sender(p)
    m = _own_machine(mid, p)
    if m["revoked_at"] or not m["armed"]:
        raise ApiError(409, "remote.not_armed", "remote control is not enabled on that machine")
    if not _online(m):
        raise ApiError(409, "remote.offline", "that machine is not connected (check the VPN and the terminal)")
    if not m["live_session"] or body.session != m["live_session"]:
        raise ApiError(409, "remote.not_live", "that session is not the one running on the machine")
    text = _CTRL.sub("", body.text).strip()
    if not text:
        raise ApiError(422, "remote.empty", "empty message")
    if cli_sync._leaks(text):
        raise ApiError(422, "remote.secret", "the message looks like it contains a secret; not sent")
    dup = _q("SELECT id, status FROM cli_remote_inbox WHERE machine_id=? AND nonce=?", (m["id"], body.nonce))
    if dup:
        return {"id": dup[0]["id"], "status": dup[0]["status"], "duplicate": True}
    now_m = time.monotonic()
    q = _sends[p.user_id]
    while q and now_m - q[0] > 60:
        q.popleft()
    if len(q) >= SEND_PER_MIN:
        raise ApiError(429, "remote.rate", "too many messages; wait a minute")
    pending = _q("SELECT COUNT(*) AS n FROM cli_remote_inbox WHERE machine_id=? AND status IN ('queued','delivered')", (m["id"],))[0]["n"]
    if pending >= MAX_QUEUED:
        raise ApiError(429, "remote.busy", "that machine still has messages waiting")
    q.append(now_m)
    now = time.time()
    rid = "r_" + secrets.token_hex(10)
    _exec("INSERT INTO cli_remote_inbox (id, owner, machine_id, session, sid, text, nonce, ts, expires, status) VALUES (?,?,?,?,?,?,?,?,?,'queued')",
          (rid, p.user_id, m["id"], body.session, m["live_sid"] or "", text, body.nonce, now, now + ttl_s()))
    _audit(p.user_id, p.token_name, "send", m["id"], body.session, f"len={len(text)}")
    return {"id": rid, "status": "queued", "expires_in": ttl_s()}


@router.get("/v1/code/cli/remote/machines/{mid}/messages")
async def messages(mid: str, limit: int = Query(20, ge=1, le=100), p: Principal = Depends(require_principal)):
    _owner_client(p)
    m = _own_machine(mid, p)
    now = time.time()
    _exec("UPDATE cli_remote_inbox SET status='expired', status_ts=? WHERE machine_id=? AND status='queued' AND expires<?", (now, m["id"], now))
    rows = _q("SELECT id, session, ts, status, status_ts, why, LENGTH(text) AS chars FROM cli_remote_inbox WHERE machine_id=? "
              "ORDER BY ts DESC LIMIT ?", (m["id"], limit))
    return {"results": rows}


@router.get("/v1/code/cli/remote/audit")
async def audit(limit: int = Query(50, ge=1, le=200), p: Principal = Depends(require_principal)):
    _owner_client(p)
    return {"results": _q("SELECT ts, actor, machine_id, session, action, detail FROM cli_remote_audit WHERE owner=? "
                          "ORDER BY n DESC LIMIT ?", (p.user_id, limit))}
