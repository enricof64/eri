# SPDX-License-Identifier: AGPL-3.0-only
"""Remote control of the `eri` CLI (SPEC §580, extended by SPEC §771 phase 1).

The owner's own clients (the browser with a real login, or an app token of the same person) may drive a
terminal session of their own machine, like an ERI Code chat: write a prompt, interrupt, change the permission
mode, answer the machine's approval requests. The server only relays closed message kinds; what a turn may do
is decided ON THE MACHINE by the session's permission mode.

Channel separation is the point of this module:
  * the driver is the owner's browser with a real login (`web_login`, the rule of `approvals.web_approver`:
    `web:<owner>` + `identity_source == "oidc"`) or a device token of the same person (`driver`). Never `lan:`, never
    an unrestricted token, never a CLI machine token, never a token outside ERI Code's client patterns (agents);
  * these are plain REST routes. They are NOT tools, and no orchestrator, agent, internal
    route or chat-completions path imports this module (tests/test_cli_remote.py checks it);
  * the payload has closed kinds (`prompt`, `interrupt`, `mode`, `answer`) and no command, path or tool field
    (`extra=forbid`); a prompt text is capped and refused when it still matches a secret pattern;
  * the machine side is outbound only (long-poll), bound to a machine secret that is shown
    once and revocable; a message is never queued for later (short TTL, 409 when the machine
    is not polling).

Off unless `CODE_CLI_REMOTE=1` AND `CODE_CLI_SYNC=1` (without the mirror there is nothing to watch).
"""
from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import os
import re
import secrets
import time
from collections import defaultdict, deque
from typing import Any, AsyncIterator, Deque, Dict, List, Optional

from fastapi import APIRouter, Depends, Header, Query, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field, model_validator

from ..auth import Principal, require_principal
from ..errors import ApiError
from . import cli_sync
from . import service as svc

router = APIRouter()

MAX_TEXT = 4000
POLL_MAX_WAIT = 25
ONLINE_S = 45                    # a machine accepts messages while its last poll is newer than this
STALE_S = 120                    # SPEC §771: the session state turns `offline` after this
SEND_PER_MIN = 10                # prompts, per person
CONTROL_PER_MIN = 30             # interrupt / mode / answer, per person (an approval must never starve behind prompts)
BOARD_PER_MIN = 60               # SPEC §779.4: its own bucket, a drag is many small ops
MAX_BOARD_QUEUED = 20            # board messages waiting, per machine
MAX_BOARD_JSON = 64 * 1024
BOARD_OPS = ("add", "edit", "move", "deps", "run", "pause", "resume", "stop", "skip", "retry", "approve", "delegate",
             "review_each", "subagents")
# the keys an op may carry: ids and text, never a command, a path or a tool
BOARD_OP_KEYS = frozenset(("op", "card", "title", "prompt", "after", "before", "column", "deps", "priority", "verify",
                           "limits", "now", "continue", "note", "on", "cap", "to", "confirm", "confirm_swap", "parallel_ok", "clean"))
POLL_PER_MIN = 60                # per machine
MAX_QUEUED = 3                   # prompts waiting, per machine
MAX_CONTROL_QUEUED = 10          # control messages waiting, per machine
MAX_OPEN_REQUESTS = 5            # approval requests open at once, per machine
MAX_STREAMS = 4                  # open SSE streams, per person
POLL_BATCH = 5
WATCH_S = 10                     # a stream seen this recently = someone watches
FLUSH_WATCHED_S = 2
AUDIT_KEEP = 2000                # rows per person
MODES = ("classic", "plan", "semi_auto", "full_auto")
STATES = ("running", "idle", "waiting")

_sends: Dict[str, Deque[float]] = defaultdict(deque)
_controls: Dict[str, Deque[float]] = defaultdict(deque)
_boards: Dict[str, Deque[float]] = defaultdict(deque)
_polls: Dict[str, Deque[float]] = defaultdict(deque)
_watch: Dict[str, float] = {}
_streams: Dict[str, int] = defaultdict(int)


def enabled() -> bool:
    return (os.environ.get("CODE_CLI_REMOTE", "") in ("1", "true", "yes")) and cli_sync.enabled()


def ttl_s() -> int:
    try:
        return max(10, min(300, int(os.environ.get("CODE_CLI_REMOTE_TTL", "60"))))
    except ValueError:
        return 60


def q_ttl_s() -> int:
    """How long an approval request stays open; no answer = deny (SPEC §771.1.5)."""
    try:
        return max(10, min(120, int(os.environ.get("CODE_CLI_REMOTE_Q_TTL", "45"))))
    except ValueError:
        return 45


def _float_env(name: str, default: float) -> float:
    try:
        return float(os.environ.get(name, default))
    except ValueError:
        return default


def reset() -> None:
    _sends.clear()
    _controls.clear()
    _boards.clear()
    _polls.clear()
    _watch.clear()
    _streams.clear()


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
CREATE TABLE IF NOT EXISTS cli_remote_requests (
  id TEXT PRIMARY KEY, owner TEXT NOT NULL, machine_id TEXT NOT NULL, session TEXT NOT NULL, kind TEXT NOT NULL,
  command TEXT NOT NULL, cwd TEXT NOT NULL, ts REAL NOT NULL, expires REAL NOT NULL,
  status TEXT NOT NULL, status_ts REAL, remember INTEGER NOT NULL DEFAULT 0);
CREATE INDEX IF NOT EXISTS cli_remote_requests_m ON cli_remote_requests(machine_id, status);
"""
_MIGRATE = (   # phase 1 of SPEC §771, on stores created by §580
    "ALTER TABLE cli_machines ADD COLUMN state TEXT",
    "ALTER TABLE cli_machines ADD COLUMN mode TEXT",
    "ALTER TABLE cli_machines ADD COLUMN proto INTEGER NOT NULL DEFAULT 1",
    "ALTER TABLE cli_remote_inbox ADD COLUMN kind TEXT NOT NULL DEFAULT 'prompt'",
    "ALTER TABLE cli_remote_inbox ADD COLUMN payload TEXT",
    "ALTER TABLE cli_machines ADD COLUMN crew_ok INTEGER NOT NULL DEFAULT 0",       # SPEC §854.4: a crew may drive it
)


def _open():
    c = cli_sync._db()
    c.executescript(_SCHEMA)
    for stmt in _MIGRATE:
        try:
            c.execute(stmt)
        except Exception:  # noqa: BLE001  (column already there)
            pass
    return c


def _q(sql: str, args: tuple = ()) -> List[Dict[str, Any]]:
    c = _open()
    try:
        with c:
            return [dict(r) for r in c.execute(sql, args).fetchall()]
    finally:
        c.close()


def _exec(sql: str, args: tuple = ()) -> int:
    c = _open()
    try:
        with c:
            return c.execute(sql, args).rowcount
    finally:
        c.close()


def _audit(owner: str, actor: str, action: str, machine: str = "", session: str = "", detail: str = "") -> None:
    """One row per event. NEVER the text of a message or a command: only its length and ids."""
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
    Never `lan:`, never an unrestricted principal."""
    return (not p.unrestricted and p.token_name == f"web:{p.user_id}"
            and getattr(p, "identity_source", "") == "oidc")


def _driver_names(p: Principal) -> None:
    """The client rules of `driver`, without the feature switch and ERI Code's gate (SPEC §771.1.2)."""
    name = (p.token_name or "").strip().lower()
    if p.unrestricted or not name or name.startswith("lan:") or getattr(p, "identity_source", "") == "lan":
        raise ApiError(403, "remote.not_allowed", "this client may not drive a machine")
    if name.startswith("web:"):
        if not web_login(p):
            raise ApiError(403, "remote.not_allowed", "a browser must be signed in with the identity provider")
        return
    if _CLI_NAME.match(name):
        raise ApiError(403, "remote.not_allowed", "a machine token cannot drive a machine")


def driver(p: Principal) -> None:
    """Who may DRIVE a machine (SPEC §771.1.2): the owner's own clients only. The browser with a real login, or a
    device token of the same person that ERI Code itself accepts (app, ERI Chat). Not `lan:`, not an unrestricted
    token, not a proxied identity without the `oidc` source, not an agent's token (outside ERI Code's client
    patterns), not a CLI machine token (a machine does not drive machines)."""
    _owner_client(p)
    _driver_names(p)


def crew_driver(p: Principal) -> None:
    """SPEC §854.4: who may create, change, confirm or start a crew that drives a machine or runs a member automatically:
    the same clients as `driver`, in the personal space; the machine feature need not be on (a coding-only crew)."""
    if getattr(p, "space", None) is not None:
        raise ApiError(403, "remote.not_allowed", "this is done from the person's own session, in the personal space")
    _driver_names(p)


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


def _state(m: Dict[str, Any], now: Optional[float] = None) -> str:
    """`running|idle|waiting|offline`: the machine reports `running|idle|waiting` on every poll; a stale poll
    (> 2 min) or a disarmed machine is `offline`; an open approval request makes it `waiting`."""
    now = now or time.time()
    if not (m["armed"] and not m["revoked_at"] and m["last_seen"] and now - m["last_seen"] < STALE_S):
        return "offline"
    if _q("SELECT 1 FROM cli_remote_requests WHERE machine_id=? AND status='open' AND expires>=?", (m["id"], now)):
        return "waiting"
    return m.get("state") if m.get("state") in STATES else "idle"


def _public(m: Dict[str, Any]) -> Dict[str, Any]:
    proto = int(m.get("proto") or 1)
    return {"id": m["id"], "name": m["name"] or "", "armed": bool(m["armed"]), "revoked": bool(m["revoked_at"]),
            "online": _online(m), "last_seen": m["last_seen"], "session": m["live_session"] or "",
            "state": _state(m), "mode": m.get("mode") or "", "modes": list(MODES),
            "crew_ok": bool(m.get("crew_ok")),
            "read_only": proto < 2}          # a machine that speaks protocol 2 follows the session's permission mode


def _own_machine(mid: str, p: Principal) -> Dict[str, Any]:
    rows = _q("SELECT * FROM cli_machines WHERE id=? AND owner=?", (mid, p.user_id))
    if not rows:
        raise ApiError(404, "remote.not_found", "machine not found")
    return rows[0]


def _expire_requests(machine_id: Optional[str] = None) -> None:
    """Open requests past their deadline become `expired` (= denied), once, each with an audit row."""
    now = time.time()
    sql = "SELECT id, owner, machine_id, session FROM cli_remote_requests WHERE status='open' AND expires<?"
    args: tuple = (now,)
    if machine_id:
        sql += " AND machine_id=?"
        args += (machine_id,)
    for r in _q(sql, args):
        if _exec("UPDATE cli_remote_requests SET status='expired', status_ts=? WHERE id=? AND status='open'", (now, r["id"])):
            _audit(r["owner"], "system", "expire", r["machine_id"], r["session"], f"request={r['id']}")


def _close_machine(m: Dict[str, Any], status: str = "expired") -> None:
    now = time.time()
    _exec("UPDATE cli_remote_inbox SET status='expired', status_ts=? WHERE machine_id=? AND status IN ('queued','delivered')",
          (now, m["id"]))
    for r in _q("SELECT id FROM cli_remote_requests WHERE machine_id=? AND status='open'", (m["id"],)):
        if _exec("UPDATE cli_remote_requests SET status=?, status_ts=? WHERE id=? AND status='open'", (status, now, r["id"])):
            _audit(m["owner"], "system", "expire", m["id"], "", f"request={r['id']}")


# ── machine side (outbound only) ─────────────────────────────────────────────

class ArmIn(BaseModel):
    name: str = Field(default="", max_length=80)


class AckIn(BaseModel):
    status: str = Field(pattern=r"^(accepted|refused|done)$")
    why: str = Field(default="", max_length=120, pattern=r"^[A-Za-z0-9 ._:-]*$")


class RequestIn(BaseModel):
    """The machine's own question («may I run this?»). Shown on the phone with ERI Code's approval card."""
    model_config = {"extra": "forbid"}
    kind: str = Field(default="command", pattern=r"^(command|write|edit|web|tool)$")
    command: str = Field(default="", max_length=1000)
    cwd: str = Field(default="", max_length=300)


class ResolveIn(BaseModel):
    """The terminal answered first (or the machine's own 45 s ran out): the cards on the phones close."""
    model_config = {"extra": "forbid"}
    decision: str = Field(pattern=r"^(allow|deny|expired)$")


@router.get("/v1/code/cli/remote/config")
async def remote_config(p: Principal = Depends(require_principal)):
    if not enabled():
        return {"enabled": False}
    _owner_client(p)
    try:
        can = driver(p) is None
    except ApiError:
        can = False
    return {"enabled": True, "ttl_s": ttl_s(), "q_ttl_s": q_ttl_s(), "max_text": MAX_TEXT,
            "poll_max_wait_s": POLL_MAX_WAIT, "web_sender": web_login(p), "can_drive": can,
            "modes": list(MODES)}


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
    _exec("UPDATE cli_machines SET armed=0, secret_hash=NULL, live_sid=NULL, live_session=NULL, state=NULL WHERE id=?", (m["id"],))
    _close_machine(m)
    _audit(p.user_id, m["token_name"], "disarm", m["id"])
    return {"armed": False}


def _deliver(r: Dict[str, Any]) -> Dict[str, Any]:
    """What the machine receives: a closed shape per kind, never a free-form command."""
    kind = r.get("kind") or "prompt"
    out: Dict[str, Any] = {"id": r["id"], "session": r["sid"], "kind": kind}
    pl = json.loads(r["payload"]) if r.get("payload") else {}
    if kind == "prompt":
        out["text"] = r["text"]
    elif kind == "mode":
        out["mode"] = pl.get("mode")
    elif kind == "answer":
        out.update({"request_id": pl.get("request_id"), "decision": pl.get("decision"), "remember": bool(pl.get("remember"))})
    elif kind == "board":
        out.update({"rev": pl.get("rev"), "ops": pl.get("ops")})
    return out


@router.get("/v1/code/cli/remote/poll")
async def poll(sid: str = Query("", max_length=80), wait: int = Query(20, ge=0, le=POLL_MAX_WAIT),
               state: str = Query("", max_length=10), mode: str = Query("", max_length=12),
               proto: int = Query(1, ge=1, le=9),
               p: Principal = Depends(require_principal), x_eri_machine: str = Header(default="")):
    """Heartbeat plus wait for messages. The machine says which session is live (`sid`), its `state`, its permission
    `mode` and the protocol it speaks; `sid` is the only session a message may name. A message is handed out ONCE
    (`queued -> delivered`, atomic); interrupts and answers go first. The answer says whether someone watches
    (`watch`, `flush_s`): the machine then flushes its mirror every ~2 s instead of 10 s."""
    m = _machine_auth(p, x_eri_machine, count=True)
    if sid and not cli_sync._SID_RE.match(sid):
        raise ApiError(422, "cli_sync.sid", "invalid session id")
    store_id = cli_sync._store_id(p.user_id, m["token_name"], sid) if sid else None
    st = state if state in STATES else None
    md = mode if mode in MODES else None
    _exec("UPDATE cli_machines SET last_seen=?, live_sid=?, live_session=?, state=?, mode=COALESCE(?, mode), proto=? WHERE id=?",
          (time.time(), sid or None, store_id, st, md, proto, m["id"]))
    deadline = time.monotonic() + wait
    while True:
        now = time.time()
        _exec("UPDATE cli_remote_inbox SET status='expired', status_ts=? WHERE machine_id=? AND status='queued' AND expires<?",
              (now, m["id"], now))
        _expire_requests(m["id"])
        out: List[Dict[str, Any]] = []
        if store_id:
            for r in _q("SELECT * FROM cli_remote_inbox WHERE machine_id=? AND status='queued' AND session=? "
                        "ORDER BY CASE kind WHEN 'interrupt' THEN 0 WHEN 'answer' THEN 1 WHEN 'mode' THEN 2 WHEN 'board' THEN 3 ELSE 4 END, ts LIMIT ?",
                        (m["id"], store_id, POLL_BATCH)):
                if _exec("UPDATE cli_remote_inbox SET status='delivered', status_ts=? WHERE id=? AND status='queued'", (now, r["id"])):
                    out.append(_deliver(r))
                    _audit(p.user_id, m["token_name"], "deliver", m["id"], r["session"], f"kind={r['kind']} len={len(r['text'])}")
        if out or time.monotonic() >= deadline:
            rev = _q("SELECT revoked_at, armed FROM cli_machines WHERE id=?", (m["id"],))
            if rev and (rev[0]["revoked_at"] or not rev[0]["armed"]):
                raise ApiError(403, "remote.revoked", "this machine is not armed for remote control")
            watched = bool(store_id) and time.monotonic() - _watch.get(store_id, -1e9) < WATCH_S
            return {"messages": out, "watch": watched, "flush_s": FLUSH_WATCHED_S if watched else 10}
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


_REDACT = [rx for rx in cli_sync._SECRET_RES]


def _mask(text: str) -> str:
    for rx in _REDACT:
        text = rx.sub("[redacted]", text)
    return _CTRL.sub("", text)


@router.post("/v1/code/cli/remote/requests")
async def open_request(body: RequestIn, p: Principal = Depends(require_principal),
                       x_eri_machine: str = Header(default="")):
    """The machine asks the owner a question about the live session; the terminal asks too, the first answer wins.
    Secret patterns are masked before storing. Expires in `CODE_CLI_REMOTE_Q_TTL` seconds (default 45): no answer = deny."""
    m = _machine_auth(p, x_eri_machine)
    if not m["live_session"]:
        raise ApiError(409, "remote.not_live", "no live session on this machine")
    _expire_requests(m["id"])
    if _q("SELECT COUNT(*) AS n FROM cli_remote_requests WHERE machine_id=? AND status='open'", (m["id"],))[0]["n"] >= MAX_OPEN_REQUESTS:
        raise ApiError(429, "remote.busy", "too many open requests on this machine")
    now = time.time()
    rid = "q_" + secrets.token_hex(10)
    _exec("INSERT INTO cli_remote_requests (id, owner, machine_id, session, kind, command, cwd, ts, expires, status) "
          "VALUES (?,?,?,?,?,?,?,?,?,'open')",
          (rid, p.user_id, m["id"], m["live_session"], body.kind, _mask(body.command), _mask(body.cwd), now, now + q_ttl_s()))
    _audit(p.user_id, m["token_name"], "request", m["id"], m["live_session"], f"kind={body.kind} len={len(body.command)}")
    _notify_request(m, rid)
    return {"id": rid, "expires_in": q_ttl_s()}


@router.post("/v1/code/cli/remote/requests/{rid}/resolve")
async def resolve_request(rid: str, body: ResolveIn, p: Principal = Depends(require_principal),
                          x_eri_machine: str = Header(default="")):
    m = _machine_auth(p, x_eri_machine)
    status = {"allow": "allowed", "deny": "denied", "expired": "expired"}[body.decision]
    n = _exec("UPDATE cli_remote_requests SET status=?, status_ts=? WHERE id=? AND machine_id=? AND status='open'",
              (status, time.time(), rid, m["id"]))
    if not n:
        raise ApiError(409, "remote.question_closed", "that request is already closed")
    _audit(p.user_id, m["token_name"], "answer", m["id"], m["live_session"] or "", f"request={rid} by=terminal {status}")
    return {"ok": True}


def _notify_request(m: Dict[str, Any], rid: str) -> None:
    """Best effort: a push of category `approval` to the owner's ERI Chat. No command text in it (the card shows it)."""
    if os.environ.get("CODE_CLI_REMOTE_NOTIFY", "1") in ("0", "false", "no"):
        return
    try:
        from .. import notify

        async def _go() -> None:
            await notify.notify(m["owner"], {"title": "ERI", "body": f"{m['name'] or 'A machine'} asks for your approval",
                                             "deep_link": f"brain://code/cli/{m['live_session']}"},
                                channel="push", category="approval", source="code", fallback=False)
        asyncio.get_running_loop().create_task(_go())
    except Exception:  # noqa: BLE001
        pass


# ── driver side (web login or the owner's app) ───────────────────────────────

class MessageIn(BaseModel):
    """Closed kinds, no command / path / tool field (`extra=forbid`)."""
    model_config = {"extra": "forbid"}
    session: str = Field(max_length=40, pattern=r"^cli-[0-9a-f]{24}$")
    nonce: str = Field(min_length=8, max_length=64, pattern=r"^[A-Za-z0-9._-]+$")
    kind: str = Field(default="prompt", pattern=r"^(prompt|interrupt|mode|answer|board)$")
    text: Optional[str] = Field(default=None, min_length=1, max_length=MAX_TEXT)
    mode: Optional[str] = Field(default=None, pattern=r"^(classic|plan|semi_auto|full_auto)$")
    auto_confirmed: bool = False
    request_id: Optional[str] = Field(default=None, pattern=r"^q_[0-9a-f]{20}$")
    decision: Optional[str] = Field(default=None, pattern=r"^(allow|deny)$")
    remember: bool = False
    # SPEC §779.4: the session board's ops (the closed set), made against revision `rev`
    rev: Optional[int] = Field(default=None, ge=0)
    ops: Optional[List[Dict[str, Any]]] = Field(default=None, min_length=1, max_length=20)

    @model_validator(mode="after")
    def _shape(self):
        need = {"prompt": {"text"}, "interrupt": set(), "mode": {"mode"}, "answer": {"request_id", "decision"},
                "board": {"rev", "ops"}}[self.kind]
        have = {k for k in ("text", "mode", "request_id", "decision", "rev", "ops") if getattr(self, k) is not None}
        if have != need:
            raise ValueError(f"kind {self.kind} takes exactly {sorted(need)}")
        if self.remember and self.kind != "answer":
            raise ValueError("remember belongs to answer")
        if self.auto_confirmed and self.kind != "mode":
            raise ValueError("auto_confirmed belongs to mode")
        if self.kind == "board":
            for o in self.ops or []:
                if o.get("op") not in BOARD_OPS or set(o) - BOARD_OP_KEYS:
                    raise ValueError("board ops take only the closed op set and its keys")
            if len(json.dumps(self.ops)) > MAX_BOARD_JSON:
                raise ValueError("board ops too big")
        return self


_CTRL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


@router.get("/v1/code/cli/remote/machines")
async def machines(p: Principal = Depends(require_principal)):
    _owner_client(p)
    rows = _q("SELECT * FROM cli_machines WHERE owner=? ORDER BY last_seen DESC", (p.user_id,))
    return {"results": [_public(m) for m in rows]}


@router.post("/v1/code/cli/remote/machines/{mid}/revoke")
async def revoke(mid: str, p: Principal = Depends(require_principal)):
    """«Scollega»: the secret is dead, open requests expired, what is waiting expired; the machine's next poll gets
    403 and stops the running turn."""
    driver(p)
    m = _own_machine(mid, p)
    _exec("UPDATE cli_machines SET revoked_at=?, armed=0, secret_hash=NULL, live_sid=NULL, live_session=NULL, state=NULL WHERE id=?",
          (time.time(), m["id"]))
    _close_machine(m)
    _audit(p.user_id, p.token_name, "revoke", m["id"])
    return {"revoked": True}


@router.post("/v1/code/cli/remote/machines/{mid}/restore")
async def restore(mid: str, p: Principal = Depends(require_principal)):
    """Lets the machine arm itself again; it does NOT arm it: only `eri remote enable` on the machine does.
    Browser with a real login only: widening access stays a deliberate act."""
    driver(p)
    if not web_login(p):
        raise ApiError(403, "remote.web_only", "only a signed-in browser may allow a machine again")
    m = _own_machine(mid, p)
    _exec("UPDATE cli_machines SET revoked_at=NULL WHERE id=?", (m["id"],))
    _audit(p.user_id, p.token_name, "restore", m["id"])
    return {"revoked": False}


def _rate(bucket: Dict[str, Deque[float]], who: str, cap: int) -> None:
    now_m = time.monotonic()
    q = bucket[who]
    while q and now_m - q[0] > 60:
        q.popleft()
    if len(q) >= cap:
        raise ApiError(429, "remote.rate", "too many messages; wait a minute")
    q.append(now_m)


def _enqueue(p: Principal, m: Dict[str, Any], body: MessageIn, text: str, payload: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    now = time.time()
    rid = "r_" + secrets.token_hex(10)
    _exec("INSERT INTO cli_remote_inbox (id, owner, machine_id, session, sid, text, nonce, ts, expires, status, kind, payload) "
          "VALUES (?,?,?,?,?,?,?,?,?,'queued',?,?)",
          (rid, p.user_id, m["id"], body.session, m["live_sid"] or "", text, body.nonce, now, now + ttl_s(), body.kind,
           json.dumps(payload) if payload else None))
    return {"id": rid, "status": "queued", "expires_in": ttl_s()}


def _board_detail(body: "MessageIn") -> str:
    """The audit of a board message: kinds, ids and lengths of the text, never the text (SPEC §779.4)."""
    parts = []
    for o in body.ops or []:
        n = sum(len(str(o.get(k) or "")) for k in ("title", "prompt", "note"))
        parts.append(f"{o.get('op')}:{str(o.get('card') or '')[:40]}:{n}")
    return f"rev={body.rev} " + ",".join(parts)


@router.post("/v1/code/cli/remote/machines/{mid}/message")
async def send_message(mid: str, body: MessageIn, p: Principal = Depends(require_principal)):
    driver(p)
    m = _own_machine(mid, p)
    if m["revoked_at"] or not m["armed"]:
        raise ApiError(409, "remote.not_armed", "remote control is not enabled on that machine")
    if not _online(m):
        raise ApiError(409, "remote.offline", "that machine is not connected (check the VPN and the terminal)")
    if not m["live_session"] or body.session != m["live_session"]:
        raise ApiError(409, "remote.not_live", "that session is not the one running on the machine")
    if int(m.get("proto") or 1) < 2 and body.kind != "prompt":
        raise ApiError(409, "remote.unsupported", "that machine's eri is too old for this (update it)")
    text, payload = "", None
    if body.kind == "prompt":
        text = _CTRL.sub("", body.text or "").strip()
        if not text:
            raise ApiError(422, "remote.empty", "empty message")
        if cli_sync._leaks(text):
            raise ApiError(422, "remote.secret", "the message looks like it contains a secret; not sent")
    elif body.kind == "mode":
        if body.mode in ("semi_auto", "full_auto") and not body.auto_confirmed:
            raise ApiError(422, "remote.auto_confirm", "Semi-auto and Full-auto need confirmation (auto_confirmed: true)")
        payload = {"mode": body.mode}
    elif body.kind == "answer":
        payload = {"request_id": body.request_id, "decision": body.decision, "remember": bool(body.remember)}
    elif body.kind == "board":
        payload = {"rev": body.rev, "ops": body.ops}
    dup = _q("SELECT id, status FROM cli_remote_inbox WHERE machine_id=? AND nonce=?", (m["id"], body.nonce))
    if dup:
        return {"id": dup[0]["id"], "status": dup[0]["status"], "duplicate": True}
    if body.kind == "prompt":
        _rate(_sends, p.user_id, SEND_PER_MIN)
        pending = _q("SELECT COUNT(*) AS n FROM cli_remote_inbox WHERE machine_id=? AND kind='prompt' AND status IN ('queued','delivered')",
                     (m["id"],))[0]["n"]
        if pending >= MAX_QUEUED:
            raise ApiError(429, "remote.busy", "that machine still has messages waiting")
    elif body.kind == "board":
        _rate(_boards, p.user_id, BOARD_PER_MIN)
        pending = _q("SELECT COUNT(*) AS n FROM cli_remote_inbox WHERE machine_id=? AND kind='board' AND status IN ('queued','delivered')",
                     (m["id"],))[0]["n"]
        if pending >= MAX_BOARD_QUEUED:
            raise ApiError(429, "remote.busy", "that machine still has messages waiting")
    else:
        _rate(_controls, p.user_id, CONTROL_PER_MIN)
        pending = _q("SELECT COUNT(*) AS n FROM cli_remote_inbox WHERE machine_id=? AND kind NOT IN ('prompt','board') AND status IN ('queued','delivered')",
                     (m["id"],))[0]["n"]
        if pending >= MAX_CONTROL_QUEUED:
            raise ApiError(429, "remote.busy", "that machine still has messages waiting")
    if body.kind == "answer":
        _expire_requests(m["id"])
        # atomic: only one answer ever wins, and only while the request is open and not expired
        now = time.time()
        n = _exec("UPDATE cli_remote_requests SET status=?, status_ts=?, remember=? WHERE id=? AND machine_id=? AND status='open' AND expires>=?",
                  ("allowed" if body.decision == "allow" else "denied", now, int(body.remember), body.request_id, m["id"], now))
        if not n:
            raise ApiError(409, "remote.question_closed", "that request is no longer open")
    if body.kind == "interrupt":                       # what was typed and not yet delivered must not run after a stop
        _exec("UPDATE cli_remote_inbox SET status='expired', status_ts=? WHERE machine_id=? AND kind='prompt' AND status='queued'",
              (time.time(), m["id"]))
    out = _enqueue(p, m, body, text, payload)
    detail = {"prompt": f"len={len(text)}", "interrupt": "", "mode": f"mode={body.mode}",
              "answer": f"request={body.request_id} {body.decision}{' remember' if body.remember else ''}",
              "board": _board_detail(body)}[body.kind]
    action = {"prompt": "send", "interrupt": "interrupt", "mode": "mode", "answer": "answer",
              "board": "board." + str((body.ops or [{}])[0].get("op"))}[body.kind]
    _audit(p.user_id, p.token_name, action, m["id"], body.session, detail)
    return out


@router.get("/v1/code/cli/remote/machines/{mid}/messages")
async def messages(mid: str, limit: int = Query(20, ge=1, le=100), p: Principal = Depends(require_principal)):
    _owner_client(p)
    m = _own_machine(mid, p)
    now = time.time()
    _exec("UPDATE cli_remote_inbox SET status='expired', status_ts=? WHERE machine_id=? AND status='queued' AND expires<?", (now, m["id"], now))
    rows = _q("SELECT id, session, kind, ts, status, status_ts, why, LENGTH(text) AS chars FROM cli_remote_inbox WHERE machine_id=? "
              "ORDER BY ts DESC LIMIT ?", (m["id"], limit))
    return {"results": rows}


def _req_public(r: Dict[str, Any], now: float) -> Dict[str, Any]:
    return {"id": r["id"], "kind": r["kind"], "command": r["command"], "cwd": r["cwd"], "status": r["status"],
            "ts": r["ts"], "expires": r["expires"], "expires_in": max(0, int(r["expires"] - now)) if r["status"] == "open" else 0}


@router.get("/v1/code/cli/remote/machines/{mid}/requests")
async def requests_list(mid: str, status: str = Query("open", pattern=r"^(open|all)$"), limit: int = Query(20, ge=1, le=100),
                        p: Principal = Depends(require_principal)):
    _owner_client(p)
    m = _own_machine(mid, p)
    _expire_requests(m["id"])
    now = time.time()
    where = " AND status='open'" if status == "open" else ""
    rows = _q(f"SELECT * FROM cli_remote_requests WHERE machine_id=?{where} ORDER BY ts DESC LIMIT ?", (m["id"], limit))
    return {"results": [_req_public(r, now) for r in rows]}


@router.get("/v1/code/cli/remote/audit")
async def audit(limit: int = Query(50, ge=1, le=200), p: Principal = Depends(require_principal)):
    _owner_client(p)
    return {"results": _q("SELECT ts, actor, machine_id, session, action, detail FROM cli_remote_audit WHERE owner=? "
                          "ORDER BY n DESC LIMIT ?", (p.user_id, limit))}


# ── live stream (SSE) ────────────────────────────────────────────────────────

def _sse(event: str, data: Dict[str, Any], eid: Optional[int] = None) -> bytes:
    head = f"id: {eid}\n" if eid is not None else ""
    return (head + f"event: {event}\ndata: " + json.dumps(data, separators=(",", ":")) + "\n\n").encode()


@router.get("/v1/code/cli/sessions/{sid}/stream")
async def stream(sid: str, request: Request, after: int = Query(-1, ge=-1),
                 last_event_id: str = Header(default="", alias="Last-Event-ID"),
                 p: Principal = Depends(require_principal)):
    """SSE of one mirrored session, for the owner's clients (SPEC §771). `event: mirror` carries the mirror's events
    (`id:` = their `seq`, so a reconnect with `Last-Event-ID` resumes with nothing lost or repeated); `state`,
    `request` and `ack` carry the machine's state, approval requests and the fate of what was sent (no ids: a
    reconnect starts from a snapshot). The `events?after=` poll stays as the fallback."""
    _owner_client(p)
    try:
        last = int(last_event_id) if last_event_id.strip() else after
    except ValueError:
        last = after
    if _streams[p.user_id] >= MAX_STREAMS:
        raise ApiError(429, "remote.too_many", "too many open streams")
    tick = max(0.02, _float_env("CODE_CLI_STREAM_TICK_S", 1.0))
    max_s = _float_env("CODE_CLI_STREAM_MAX_S", 300.0)

    sess = cli_sync._owned(sid, p)
    mid_of_session = _mid(p.user_id, sess["machine"])

    def _machine() -> Optional[Dict[str, Any]]:
        r = _q("SELECT * FROM cli_machines WHERE id=?", (mid_of_session,))
        return r[0] if r else None

    async def gen() -> AsyncIterator[bytes]:
        nonlocal last
        _streams[p.user_id] += 1
        started = time.monotonic()
        last_state: Optional[str] = None
        req_seen: Dict[str, str] = {}
        msg_seen: Dict[str, str] = {}
        beat = 0.0
        first = True
        try:
            yield b"retry: 3000\n\n"
            while time.monotonic() - started < max_s:
                if await request.is_disconnected():
                    return
                _watch[sid] = time.monotonic()
                out: List[bytes] = []
                m = _machine()
                if m:
                    _expire_requests(m["id"])
                    live = m["live_session"] == sid
                    snap = {"state": _state(m) if live else "offline", "mode": m.get("mode") or "", "machine": m["name"] or "", "machine_id": m["id"],
                            "online": _online(m) and live, "can_drive": live and int(m.get("proto") or 1) >= 2}
                else:
                    snap = {"state": "offline", "mode": "", "machine": "", "machine_id": "", "online": False, "can_drive": False}
                key = json.dumps(snap, sort_keys=True)
                if key != last_state:
                    last_state = key
                    out.append(_sse("state", snap))
                if m:
                    now = time.time()
                    for r in _q("SELECT * FROM cli_remote_requests WHERE machine_id=? AND session=? ORDER BY ts DESC LIMIT 20", (m["id"], sid)):
                        if req_seen.get(r["id"]) != r["status"] and (not first or r["status"] == "open"):
                            out.append(_sse("request", _req_public(r, now)))
                        req_seen[r["id"]] = r["status"]
                    for r in _q("SELECT id, kind, status, why FROM cli_remote_inbox WHERE machine_id=? AND session=? ORDER BY ts DESC LIMIT 20",
                                (m["id"], sid)):
                        if msg_seen.get(r["id"]) != r["status"] and (not first or r["status"] in ("queued", "delivered", "accepted")):
                            out.append(_sse("ack", {"id": r["id"], "kind": r["kind"], "status": r["status"], "why": r["why"] or ""}))
                        msg_seen[r["id"]] = r["status"]
                first = False
                for r in _q("SELECT event_id, seq, ts, kind, body FROM cli_events WHERE session_id=? AND seq>? ORDER BY seq LIMIT 200", (sid, last)):
                    last = r["seq"]
                    out.append(_sse("mirror", {"id": r["event_id"], "seq": r["seq"], "ts": r["ts"], "kind": r["kind"],
                                               "body": json.loads(r["body"])}, eid=r["seq"]))
                if out:
                    beat = time.monotonic()
                    for chunk in out:
                        yield chunk
                elif time.monotonic() - beat > 15:
                    beat = time.monotonic()
                    yield b": hb\n\n"
                await asyncio.sleep(tick)
        finally:
            _streams[p.user_id] = max(0, _streams[p.user_id] - 1)

    return StreamingResponse(gen(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})


# ── SPEC §854.4: a crew's remote slot ────────────────────────────────────────
# §580.2 said «not a tool» and kept every model-facing module away from this file. That stays true: the model of a
# crew member never reaches a machine. What changes is ONE narrow door for the crew RUNNER (deterministic code, not a
# model), which acts for the owner under TWO explicit consents the owner gave beforehand:
#   * per machine: `POST …/machines/{mid}/crew {enabled}` from the browser with a real login (`web_login`, the same
#     rule as a sender), off by default, revoked with the machine;
#   * per slot: `opt_in` and the consent level chosen in the crew (the SAME modes as ERI Code: classic, plan,
#     semi_auto, full_auto; classic by default, the two automatic ones need `auto_confirmed` exactly as there).
# The crew's principal must be the machine's owner, personal space, not unrestricted. Nothing else of this file is
# reachable from a crew: the payload is the same closed `prompt`/`mode`/`interrupt` messages, with the same limits,
# the secret check and the audit (no content). In `classic` the machine asks the person for every action (the
# approval requests of §771 reach the phone); a crew never answers them.

class CrewIn(BaseModel):
    model_config = {"extra": "forbid"}
    enabled: bool


@router.post("/v1/code/cli/remote/machines/{mid}/crew")
async def crew_optin(mid: str, body: CrewIn, p: Principal = Depends(require_principal)):
    _owner_client(p)
    if not web_login(p):
        raise ApiError(403, "remote.web_only", "only the owner's browser, signed in with the identity provider, may allow crews")
    m = _own_machine(mid, p)
    _exec("UPDATE cli_machines SET crew_ok=? WHERE id=?", (int(body.enabled), m["id"]))
    _audit(p.user_id, p.token_name, "crew.optin" if body.enabled else "crew.optout", m["id"], "", "")
    return {"machine": _public(_own_machine(mid, p))}


def crew_machine(p: Principal, mid: str) -> Dict[str, Any]:
    """The machine a crew may drive for `p`, or the precise refusal (checked again at every message)."""
    _owner_client(p)                  # feature on, personal space, and who may use ERI Code (as for a person's own message)
    if p.unrestricted:
        raise ApiError(403, "remote.not_allowed", "a crew drives a machine only for its owner, in the personal space")
    m = _own_machine(mid, p)
    if m["revoked_at"] or not m["armed"]:
        raise ApiError(409, "remote.not_armed", "remote control is not enabled on that machine")
    if not m.get("crew_ok"):
        raise ApiError(403, "remote.crew_not_allowed", "this machine has not been allowed to take work from a crew")
    if int(m.get("proto") or 1) < 2:
        raise ApiError(409, "remote.unsupported", "that machine's eri is too old for a crew (update it)")
    if not _online(m):
        raise ApiError(409, "remote.offline", "that machine is not connected (check the VPN and the terminal)")
    if not m["live_session"]:
        raise ApiError(409, "remote.not_live", "no session is running on that machine")
    return m


def _crew_send(p: Principal, m: Dict[str, Any], kind: str, ref: str = "", **fields: Any) -> str:
    body = MessageIn(session=m["live_session"], nonce="crew-" + secrets.token_hex(8), kind=kind, **fields)
    text = ""
    payload = None
    if kind == "prompt":
        text = _CTRL.sub("", body.text or "").strip()
        if not text:
            raise ApiError(422, "remote.empty", "empty message")
        if cli_sync._leaks(text):
            raise ApiError(422, "remote.secret", "the message looks like it contains a secret; not sent")
        _rate(_sends, p.user_id, SEND_PER_MIN)
        n = _q("SELECT COUNT(*) AS n FROM cli_remote_inbox WHERE machine_id=? AND kind='prompt' AND status IN ('queued','delivered')",
               (m["id"],))[0]["n"]
        if n >= MAX_QUEUED:
            raise ApiError(429, "remote.busy", "that machine still has messages waiting")
    else:
        if kind == "mode":
            if body.mode in ("semi_auto", "full_auto") and not body.auto_confirmed:
                raise ApiError(422, "remote.auto_confirm", "Semi-auto and Full-auto need confirmation (auto_confirmed: true)")
            payload = {"mode": body.mode}
        _rate(_controls, p.user_id, CONTROL_PER_MIN)
    out = _enqueue(p, m, body, text, payload)
    extra = f" {ref}" if ref else ""          # crew and run ids: never content
    _audit(p.user_id, "crew", {"prompt": "crew.send", "mode": "crew.mode", "interrupt": "crew.interrupt"}[kind],
           m["id"], body.session, ({"prompt": f"len={len(text)}", "mode": f"mode={body.mode}", "interrupt": ""}[kind] + extra).strip())
    return out["id"]


async def crew_drive(p: Principal, mid: str, text: str, mode: str = "classic", auto_confirmed: bool = False,
                     timeout_s: float = 900.0, poll_s: float = 2.0, ref: str = "") -> str:
    """Send ONE prompt to the machine in the slot's consent `mode` and wait for the session to go idle; returns the
    assistant's last message after it. A timeout interrupts the machine and raises 504. The machine's previous permission mode
    is put back at the end, whatever happened (the crew never leaves a machine more permissive than it found it); `ref` is
    «crew=<id> run=<id>» for the audit rows."""
    if mode not in MODES:
        raise ApiError(422, "remote.bad_mode", "mode: one of " + ", ".join(MODES))
    m = crew_machine(p, mid)
    base = (_q("SELECT COALESCE(MAX(seq), -1) AS s FROM cli_events WHERE session_id=?", (m["live_session"],)) or [{"s": -1}])[0]["s"]
    before = m.get("mode") if m.get("mode") in MODES else ""
    changed = False
    try:
        if (before or "classic") != mode:
            _crew_send(p, m, "mode", ref=ref, mode=mode, auto_confirmed=bool(auto_confirmed))
            changed = True
        rid = _crew_send(p, m, "prompt", ref=ref, text=text)
        return await _wait(p, mid, rid, base, timeout_s, poll_s, ref)
    finally:
        if changed and before:
            try:                                       # the person's own earlier setting: restoring it needs no new confirmation
                _crew_send(p, _own_machine(mid, p), "mode", ref=(ref + " restore").strip(), mode=before, auto_confirmed=True)
            except ApiError:
                pass


async def _wait(p: Principal, mid: str, rid: str, base: int, timeout_s: float, poll_s: float, ref: str) -> str:
    m = _own_machine(mid, p)
    deadline = time.monotonic() + timeout_s
    started = False
    while time.monotonic() < deadline:
        await asyncio.sleep(poll_s)
        m = _own_machine(mid, p)
        if m["revoked_at"] or not m["armed"] or not m.get("crew_ok"):
            raise ApiError(409, "remote.crew_revoked", "the machine was revoked or the crew's access withdrawn")
        row = _q("SELECT status FROM cli_remote_inbox WHERE id=?", (rid,))
        st = row[0]["status"] if row else "expired"
        if st in ("expired", "rejected", "failed"):
            raise ApiError(409, "remote.not_delivered", "the machine did not take the message")
        if st in ("delivered", "accepted") and _state(m) == "running":
            started = True
        if st in ("delivered", "accepted") and _state(m) == "idle" and (started or time.monotonic() > deadline - timeout_s + 3 * poll_s):
            msg = _q("SELECT body FROM cli_events WHERE session_id=? AND seq>? AND kind='message' ORDER BY seq DESC LIMIT 20",
                     (m["live_session"], base))
            for r in msg:
                b = json.loads(r["body"])
                if b.get("role") == "assistant" and str(b.get("text") or "").strip():
                    return _mask(str(b["text"]))[:12000]
            if started:
                return ""
    try:
        _crew_send(p, _own_machine(mid, p), "interrupt", ref=ref)
    except ApiError:
        pass
    raise ApiError(504, "remote.crew_timeout", "the machine did not finish in time (interrupted)")
