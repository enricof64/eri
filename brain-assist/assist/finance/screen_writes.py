# SPDX-License-Identifier: MPL-2.0
"""ERI Finance: the person's own edits of the native ledger, from the app (docs/dev/eri-finance-app-writes.md; design: docs/dev/eri-finance-app-writes.md).

Not the card route (`writes.py`, SPEC 919: a phone approval for statements and bank links). Here the person IS on the phone, typing in
their own app: record, correct, delete or restore ONE activity (buy, sell, dividend, fee, interest, tax, deposit, withdrawal). The
guards are different and all live here:

- an explicit table of method+path entries, no wildcard write, no bulk, nothing the body can widen (`extra=forbid`, every number a
  string, at most 4 KB of `application/json`);
- the person's own session only (no work-space token, no unrestricted token), and the identity that reaches the finance service is
  the signed one of THAT person: the body and the URL name nobody;
- `Idempotency-Key` is REQUIRED on every write. The first answer (success or a deterministic refusal) is stored per (person, key)
  and returned again on a retry with the same body; the same key with another body is refused; a timeout stores nothing, so the
  retry may run;
- the risky writes (a delete, a restore, a value at or above `FINANCE_SCREEN_CONFIRM_ABOVE`) need a single-use confirmation token,
  bound to the exact request and handed out by `check` (the app asks for it only after its confirmation sheet and its re-unlock);
- every success carries its inverse (`undo`); the inverse may skip the confirmation only through `X-Undo-Of: <original key>`, once,
  within `FINANCE_SCREEN_UNDO_WINDOW_S`;
- per-person rate limits; one log line per write with the operation and short hashes only: never a value, a note or an id.

Off unless `FINANCE_SCREEN_WRITES_ENABLED` and the screens (`FINANCE_VIEW_ENABLED`) are on; the finance service has its own switch.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import logging
import os
import re
import secrets
import sqlite3
import threading
import time
from collections import defaultdict, deque
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Any, Deque, Dict, List, Literal, Optional, Tuple

import httpx
from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, ConfigDict, Field, field_validator

from .. import approvals, http, spaces
from ..auth import Principal, require_principal
from ..errors import ApiError
from . import view as finance_view

log = logging.getLogger("brain-assist.finance-screen-writes")
router = APIRouter(prefix="/v1/finance/view/portfolio/activities")
UPSTREAM = "/app/view/v1/native/portfolio/screen"
MAX_BODY = 4096
KEY_RX = re.compile(r"^[A-Za-z0-9_\-]{16,64}$")
ACT_RX = re.compile(r"^act-[0-9a-f]{24}$")
ID_RX = r"^[A-Za-z0-9_.\-]{1,80}$"
DEC_RX = re.compile(r"^[0-9]{1,13}(\.[0-9]{1,8})?$")
TYPES = ("BUY", "SELL", "DIVIDEND", "FEE", "INTEREST", "TAX", "DEPOSIT", "WITHDRAWAL")
#: the whole write surface of this module, method + path template. A test pins it; nothing else is added at run time.
ROUTES: Tuple[Tuple[str, str], ...] = (
    ("POST", "/v1/finance/view/portfolio/activities/check"),
    ("POST", "/v1/finance/view/portfolio/activities"),
    ("PUT", "/v1/finance/view/portfolio/activities/{activity_id}"),
    ("DELETE", "/v1/finance/view/portfolio/activities/{activity_id}"),
    ("POST", "/v1/finance/view/portfolio/activities/{activity_id}/restore"),
)
_ASKED: Dict[str, Deque[float]] = defaultdict(deque)
_CHECKED: Dict[str, Deque[float]] = defaultdict(deque)
_LOCK = threading.Lock()
_SECRET = secrets.token_bytes(32)
STALE_PENDING_S = 120.0


def _flag(name: str) -> bool:
    return (os.environ.get(name) or "").strip().lower() in ("1", "true", "yes", "on")


def enabled() -> bool:
    return _flag("FINANCE_SCREEN_WRITES_ENABLED") and finance_view.enabled()


def _int_env(name: str, default: int) -> int:
    try:
        return max(1, int(os.environ.get(name, str(default))))
    except ValueError:
        return default


def per_hour() -> int:
    return _int_env("FINANCE_SCREEN_WRITES_PER_HOUR", 60)


def per_minute() -> int:
    return _int_env("FINANCE_SCREEN_WRITES_PER_MINUTE", 10)


def checks_per_hour() -> int:
    return _int_env("FINANCE_SCREEN_CHECKS_PER_HOUR", 240)


def undo_window_s() -> int:
    return _int_env("FINANCE_SCREEN_UNDO_WINDOW_S", 600)


def confirm_above() -> Decimal:
    try:
        return Decimal(os.environ.get("FINANCE_SCREEN_CONFIRM_ABOVE", "5000"))
    except InvalidOperation:
        return Decimal("5000")


def _secret() -> bytes:
    s = os.environ.get("FINANCE_SCREEN_SECRET") or ""
    return s.encode() if len(s) >= 24 else _SECRET


def _h(x: str, n: int = 8) -> str:
    return hashlib.sha256(x.encode()).hexdigest()[:n]


# ── bodies ──────────────────────────────────────────────────────────────────

class ActivityBody(BaseModel):
    """One activity as the app types it. Numbers are strings, never JSON numbers; the service validates again."""
    model_config = ConfigDict(extra="forbid")
    account_id: str = Field(pattern=ID_RX)
    day: str = Field(pattern=r"^[0-9]{4}-[0-9]{2}-[0-9]{2}$")
    type: Literal["BUY", "SELL", "DIVIDEND", "FEE", "INTEREST", "TAX", "DEPOSIT", "WITHDRAWAL"]
    instrument: Optional[str] = Field(default=None, pattern=ID_RX)
    quantity: Optional[str] = None
    unit_price: Optional[str] = None
    amount: Optional[str] = None
    fee: Optional[str] = None
    tax: Optional[str] = None
    currency: str = Field(default="EUR", pattern=r"^[A-Z]{3}$")
    note: str = Field(default="", max_length=300)
    rank: int = Field(default=0, ge=0, le=999)

    @field_validator("quantity", "unit_price", "amount", "fee", "tax")
    @classmethod
    def _decimal(cls, v: Optional[str]) -> Optional[str]:
        if v is not None and not DEC_RX.match(v):
            raise ValueError("a plain decimal string")
        return v

    @field_validator("day")
    @classmethod
    def _day(cls, v: str) -> str:
        d = date.fromisoformat(v)
        if d > date.today() or d.year < 1990:
            raise ValueError("a date from 1990 to today")
        return v

    @field_validator("note")
    @classmethod
    def _note(cls, v: str) -> str:
        return re.sub(r"[\x00-\x1f\x7f]", " ", v).strip()

    def wire(self) -> Dict[str, Any]:
        return {k: v for k, v in self.model_dump().items() if v is not None}

    def value(self) -> Decimal:
        """The size of the trade, for the confirmation threshold: the amount, else quantity x unit price (no currency conversion, on
        purpose: a foreign amount is compared as written, so a currency worth more per unit asks less often: the owner sets the threshold knowing that)."""
        amt = Decimal(self.amount or "0")
        return amt if amt > 0 else Decimal(self.quantity or "0") * Decimal(self.unit_price or "0")


class EditBody(BaseModel):
    """A correction names only what changes. The account, the kind and the instrument of a row never change (delete and record again)."""
    model_config = ConfigDict(extra="forbid")
    day: Optional[str] = Field(default=None, pattern=r"^[0-9]{4}-[0-9]{2}-[0-9]{2}$")
    quantity: Optional[str] = None
    unit_price: Optional[str] = None
    amount: Optional[str] = None
    fee: Optional[str] = None
    tax: Optional[str] = None
    currency: Optional[str] = Field(default=None, pattern=r"^[A-Z]{3}$")
    note: Optional[str] = Field(default=None, max_length=300)

    _decimal = field_validator("quantity", "unit_price", "amount", "fee", "tax")(ActivityBody._decimal.__func__)
    _day = field_validator("day")(lambda cls, v: v if v is None else ActivityBody._day.__func__(cls, v))
    _note = field_validator("note")(lambda cls, v: v if v is None else ActivityBody._note.__func__(cls, v))

    def wire(self) -> Dict[str, Any]:
        return {k: v for k, v in self.model_dump().items() if v is not None}


class CheckBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    operation: Literal["create", "edit", "delete", "restore"]
    activity_id: Optional[str] = Field(default=None, pattern=ACT_RX.pattern)
    args: Optional[Dict[str, Any]] = None


# ── gates ───────────────────────────────────────────────────────────────────

def _window(q: Deque[float], now: float, span: float) -> int:
    while q and q[0] < now - span:
        q.popleft()
    return len(q)


def _gate(p: Principal, *, check: bool = False) -> str:
    if not enabled():
        raise ApiError(404, "finance.writes_disabled", "finance screen writes are not enabled on this server")
    if getattr(p, "space", None) is not None or p.unrestricted:
        raise ApiError(403, "finance.personal_only", "finance edits are made from your own session")
    who = str(spaces.person(p) or p.user_id)
    now = time.time()
    with _LOCK:
        if check:
            q = _CHECKED[who]
            if _window(q, now, 3600) >= checks_per_hour():
                raise ApiError(429, "finance.too_many", "too many finance requests this hour")
            q.append(now)
        else:
            q = _ASKED[who]
            if _window(q, now, 3600) >= per_hour() or _window(q, now, 60) >= per_minute():
                raise ApiError(429, "finance.too_many", "too many finance edits: wait a moment")
            q.append(now)
    return who


async def _json_body(request: Request) -> Dict[str, Any]:
    ct = (request.headers.get("content-type") or "").split(";")[0].strip().lower()
    if ct != "application/json":
        raise ApiError(415, "finance.invalid", "the body must be application/json")
    n = request.headers.get("content-length")
    if n and n.isdigit() and int(n) > MAX_BODY:
        raise ApiError(413, "finance.too_large", "the request is too large")
    raw = await request.body()
    if len(raw) > MAX_BODY:
        raise ApiError(413, "finance.too_large", "the request is too large")
    try:
        d = json.loads(raw or b"null")
    except ValueError:
        raise ApiError(422, "finance.invalid", "a JSON object body is expected")
    if not isinstance(d, dict):
        raise ApiError(422, "finance.invalid", "a JSON object body is expected")
    return d


def _model(cls, data: Dict[str, Any]):
    try:
        return cls(**data)
    except ValueError as e:                                   # names the fields, never the values
        errs = getattr(e, "errors", None)
        fields = sorted({".".join(str(x) for x in er.get("loc", ())) or "?" for er in errs()}) if callable(errs) else []
        raise ApiError(422, "finance.invalid", ("invalid fields: " + ", ".join(fields))[:200] if fields else "invalid request")


def _key(request: Request) -> str:
    k = request.headers.get("idempotency-key") or ""
    if not KEY_RX.match(k):
        raise ApiError(400, "finance.idempotency_key_required",
                       "send an Idempotency-Key header: 16 to 64 letters, digits, - or _, new for each intent and reused on its retries")
    return k


# ── the idempotency store (sqlite: a restart in the middle of a retry loop must not lose it) ──────────

def _db_path() -> str:
    return os.environ.get("FINANCE_SCREEN_IDEM_STORE") or os.path.join(os.path.dirname(approvals._store()) or ".", "finance_screen_idem.sqlite")


def _db() -> sqlite3.Connection:
    path = _db_path()
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    fresh = not os.path.exists(path)
    c = sqlite3.connect(path, timeout=10, isolation_level=None)
    if fresh:
        os.chmod(path, 0o600)
    c.execute("PRAGMA journal_mode=WAL")
    c.execute("PRAGMA secure_delete=ON")
    c.execute("CREATE TABLE IF NOT EXISTS idem (who TEXT NOT NULL, k TEXT NOT NULL, body_hash TEXT NOT NULL, state TEXT NOT NULL, "
              "status INTEGER, response TEXT, created REAL NOT NULL, undone INTEGER NOT NULL DEFAULT 0, PRIMARY KEY (who, k))")
    c.execute("CREATE TABLE IF NOT EXISTS confirm_used (h TEXT PRIMARY KEY, exp REAL NOT NULL)")
    return c


def _purge(c: sqlite3.Connection, now: float) -> None:
    c.execute("DELETE FROM idem WHERE created < ?", (now - 24 * 3600,))
    c.execute("DELETE FROM confirm_used WHERE exp < ?", (now,))


def _begin(who: str, key: str, body_hash: str) -> Optional[Tuple[int, Dict[str, Any]]]:
    """None = this request owns the key now. A (status, body) = the stored answer of an earlier identical request."""
    now = time.time()
    w, k = _h(who, 16), _h(key, 32)
    with _LOCK:
        c = _db()
        try:
            _purge(c, now)
            row = c.execute("SELECT body_hash, state, status, response, created FROM idem WHERE who=? AND k=?", (w, k)).fetchone()
            if row is not None and row[1] == "pending" and now - row[4] > STALE_PENDING_S:
                c.execute("DELETE FROM idem WHERE who=? AND k=?", (w, k))          # an owner that died: the retry may run
                row = None
            if row is None:
                c.execute("INSERT INTO idem (who, k, body_hash, state, created) VALUES (?,?,?,?,?)", (w, k, body_hash, "pending", now))
                return None
            if row[0] != body_hash:
                raise ApiError(422, "finance.idempotency_key_reused", "this Idempotency-Key was used for a different request")
            if row[1] == "pending":
                raise ApiError(409, "finance.in_progress", "the same request is still running: retry in a moment")
            return int(row[2]), json.loads(row[3])
        finally:
            c.close()


def _finish(who: str, key: str, status: int, body: Dict[str, Any]) -> None:
    with _LOCK:
        c = _db()
        try:
            c.execute("UPDATE idem SET state='done', status=?, response=? WHERE who=? AND k=?",
                      (status, json.dumps(body, sort_keys=True), _h(who, 16), _h(key, 32)))
        finally:
            c.close()


def _abandon(who: str, key: str) -> None:
    with _LOCK:
        c = _db()
        try:
            c.execute("DELETE FROM idem WHERE who=? AND k=? AND state='pending'", (_h(who, 16), _h(key, 32)))
        finally:
            c.close()


def _take_undo(who: str, orig_key: str, op: str, activity_id: str) -> bool:
    """Spend the one undo of an earlier write: it must be this person's, done, inside the window, and its inverse must be exactly this."""
    now = time.time()
    with _LOCK:
        c = _db()
        try:
            row = c.execute("SELECT status, response, undone FROM idem WHERE who=? AND k=? AND state='done'",
                            (_h(who, 16), _h(orig_key, 32))).fetchone()
            if row is None or row[0] != 200 or row[2]:
                return False
            u = (json.loads(row[1]).get("undo") or {})
            if u.get("operation") != op or u.get("activity_id") != activity_id or float(u.get("until") or 0) < now:
                return False
            return c.execute("UPDATE idem SET undone=1 WHERE who=? AND k=? AND undone=0", (_h(who, 16), _h(orig_key, 32))).rowcount == 1
        finally:
            c.close()


def _release(token: str) -> None:
    """A token spent by a write that then did not get an answer (timeout, 5xx) goes back: the retry of the SAME request must be able to use it."""
    with _LOCK:
        c = _db()
        try:
            c.execute("DELETE FROM confirm_used WHERE h=?", (_h(token, 32),))
        finally:
            c.close()


def _give_back_undo(who: str, orig_key: str) -> None:
    with _LOCK:
        c = _db()
        try:
            c.execute("UPDATE idem SET undone=0 WHERE who=? AND k=?", (_h(who, 16), _h(orig_key, 32)))
        finally:
            c.close()


# ── confirmation tokens ─────────────────────────────────────────────────────

def _canon(payload: Dict[str, Any]) -> str:
    return hashlib.sha256(json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def reasons_for(op: str, args: Any) -> List[str]:
    """Every correction, delete and restore asks (the app has just shown the before and after through `check`, so it costs nothing);
    a new row asks only when it is big."""
    out: List[str] = []
    if op in ("edit", "delete", "restore"):
        out.append(op)
    if op == "create" and args is not None and args.value() >= confirm_above():
        out.append("amount_above_threshold")
    return out


def _mint(who: str, op: str, body_hash: str) -> Tuple[str, int]:
    exp = int(time.time()) + 300
    sig = hmac.new(_secret(), f"{who}|{op}|{body_hash}|{exp}".encode(), hashlib.sha256).digest()
    return f"{exp}.{base64.urlsafe_b64encode(sig).decode().rstrip('=')}", exp


def _spend(who: str, op: str, body_hash: str, token: str) -> bool:
    try:
        exp_s, sig_s = token.split(".", 1)
        exp = int(exp_s)
    except ValueError:
        return False
    now = time.time()
    want = hmac.new(_secret(), f"{who}|{op}|{body_hash}|{exp}".encode(), hashlib.sha256).digest()
    got = base64.urlsafe_b64decode(sig_s + "=" * (-len(sig_s) % 4)) if re.fullmatch(r"[A-Za-z0-9_\-]{20,64}", sig_s) else b""
    if exp < now or not hmac.compare_digest(want, got):
        return False
    with _LOCK:
        c = _db()
        try:
            try:
                c.execute("INSERT INTO confirm_used (h, exp) VALUES (?,?)", (_h(token, 32), exp))
            except sqlite3.IntegrityError:
                return False                                   # a token buys one write
            return True
        finally:
            c.close()


# ── the finance service, as the caller ──────────────────────────────────────

_CONFLICTS = {"already_recorded": "finance.already_recorded", "stale": "finance.stale", "not_native": "finance.not_native"}


def _detail(r: httpx.Response) -> str:
    try:
        d = r.json().get("detail")
    except ValueError:
        d = None
    return str(d)[:200] if isinstance(d, str) and d else f"HTTP {r.status_code}"


async def _upstream(who: str, path: str, body: Dict[str, Any]) -> Tuple[int, Dict[str, Any]]:
    """(status, body). A deterministic refusal comes back as an `{"error": ...}` body with its status; a transport failure or a
    5xx raises (and the caller stores nothing, so a retry may run)."""
    base, headers = await finance_view.target_for(who)
    try:
        r = await http.client().request("POST", base + UPSTREAM + path, json=body, headers={"Accept": "application/json", **headers},
                                        timeout=25.0)
    except httpx.TimeoutException:
        raise ApiError(504, "finance.timeout", "ERI Finance did not answer in time")
    except httpx.HTTPError as e:
        raise ApiError(502, "finance.provider_error", f"ERI Finance unreachable ({type(e).__name__})")
    if r.status_code < 400:
        try:
            d = r.json()
        except ValueError:
            raise ApiError(502, "finance.provider_error", "unreadable answer from ERI Finance")
        return 200, d if isinstance(d, dict) else {}
    d = _detail(r)
    if r.status_code == 404:
        if "not enabled" in d:
            return 404, {"error": {"code": "finance.writes_disabled", "message": "finance screen writes are not enabled for you"}}
        return 404, {"error": {"code": "finance.not_found", "message": "no such account or activity"}}
    if r.status_code == 409:
        return 409, {"error": {"code": _CONFLICTS.get(d, "finance.conflict"), "message": d if d in _CONFLICTS else "the data changed: reload and retry"}}
    if r.status_code in (400, 422):
        return 422, {"error": {"code": "finance.invalid", "message": d}}
    if r.status_code == 403:
        return 403, {"error": {"code": "finance.forbidden", "message": "not allowed"}}
    raise ApiError(502, "finance.provider_error", "ERI Finance refused the request")


def _replay(status: int, body: Dict[str, Any]):
    if status >= 400:
        e = body.get("error") or {}
        raise ApiError(status, str(e.get("code") or "finance.invalid"), str(e.get("message") or "refused"))
    return body


# ── routes ──────────────────────────────────────────────────────────────────

def _op_payload(op: str, activity_id: Optional[str], args: Any) -> Tuple[str, Dict[str, Any]]:
    if op == "create":
        return "activity_create", args.wire()
    if op == "edit":
        return "activity_edit", {**args.wire(), "replaces": activity_id}
    return ("activity_void" if op == "delete" else "activity_restore"), {"activity_id": activity_id}


def _audit(op: str, who: str, key: str, status: int, t0: float, replay: bool = False) -> None:
    log.info("finance.screen_write op=%s who=%s key=%s status=%s ms=%d replay=%s", op, _h(who), _h(key), status,
             int((time.time() - t0) * 1000), replay)


@router.post("/check")
async def check(request: Request, p: Principal = Depends(require_principal)):
    """Validates the intended edit in the finance service (nothing is written) and, when it is valid, hands out the confirmation token
    for exactly this request. The answer says whether the write will ask for the token and why; `before` is the row as it is now."""
    who = _gate(p, check=True)
    cb = _model(CheckBody, await _json_body(request))
    if cb.operation in ("create", "edit") and cb.args is None:
        raise ApiError(422, "finance.invalid", "invalid fields: args")
    if cb.operation in ("edit", "delete", "restore") and not cb.activity_id:
        raise ApiError(422, "finance.invalid", "invalid fields: activity_id")
    if cb.operation in ("delete", "restore") and cb.args is not None or cb.operation == "create" and cb.activity_id:
        raise ApiError(422, "finance.invalid", "invalid fields")
    args = _model(ActivityBody, cb.args) if cb.operation == "create" else _model(EditBody, cb.args) if cb.operation == "edit" else None
    if cb.operation == "edit" and not args.wire():
        raise ApiError(422, "finance.invalid", "nothing to change")
    cb = (cb.operation, cb.activity_id, args)
    up_op, payload = _op_payload(cb[0], cb[1], cb[2])
    status, out = await _upstream(who, "/check", {"operation": up_op, "args": payload})
    _replay(status, out)
    wire = {"operation": up_op, "args": payload}
    reasons = reasons_for(cb[0], cb[2])
    token, exp = _mint(who, up_op, _canon(wire))
    return {"valid": True, "operation": cb[0], "before": out.get("before"), "after": out.get("after"), "noop": bool(out.get("noop")),
            "confirm_required": bool(reasons), "reasons": reasons, "confirm": {"token": token, "expires_at": exp}}


async def _write(request: Request, p: Principal, op: str, activity_id: Optional[str], args: Any):
    t0 = time.time()
    who = _gate(p)
    key = _key(request)
    up_op, payload = _op_payload(op, activity_id, args)
    wire = {"operation": up_op, "args": payload}
    bh = _canon(wire)
    stored = _begin(who, key, bh)
    if stored is not None:
        _audit(up_op, who, key, stored[0], t0, replay=True)
        return _replay(*stored)
    undo_of = request.headers.get("x-undo-of") or ""
    spent_undo = False
    spent_token = ""
    try:
        reasons = reasons_for(op, args)
        if undo_of and KEY_RX.match(undo_of) and activity_id and _take_undo(who, undo_of, up_op, activity_id):
            spent_undo = True                          # the inverse of a write of this person, once, inside the window
        elif reasons:
            tok = request.headers.get("x-finance-confirm") or ""
            if not _spend(who, up_op, bh, tok):
                raise ApiError(403, "finance.confirm_required", "confirm this edit first (" + ", ".join(reasons) + ")")
            spent_token = tok
        status, out = await _upstream(who, "/write", wire)
    except ApiError as e:
        if spent_undo:
            _give_back_undo(who, undo_of)
        if e.status_code >= 500 or e.code == "finance.confirm_required":
            if spent_token and e.status_code >= 500:
                _release(spent_token)                   # the retry of this very request needs it again
            _abandon(who, key)                          # nothing was decided: the same key may be used again
            _audit(up_op, who, key, e.status_code, t0)
            raise
        _finish(who, key, e.status_code, {"error": {"code": e.code, "message": e.message}})
        _audit(up_op, who, key, e.status_code, t0)
        raise
    if status >= 400:
        if spent_undo:
            _give_back_undo(who, undo_of)
        _finish(who, key, status, out)
        _audit(up_op, who, key, status, t0)
        return _replay(status, out)
    u = out.get("undo") or {}
    body = {"status": "done", "operation": op, "activity_id": out.get("activity_id") or out.get("voided") or out.get("restored"),
            "replaces": out.get("replaces"),
            "undo": {"operation": u.get("operation"), "activity_id": u.get("activity_id"), "until": int(time.time()) + undo_window_s()}}
    body = {k: v for k, v in body.items() if v is not None}
    _finish(who, key, 200, body)
    _audit(up_op, who, key, 200, t0)
    return body


@router.post("")
async def create(request: Request, p: Principal = Depends(require_principal)):
    return await _write(request, p, "create", None, _model(ActivityBody, await _json_body(request)))


@router.put("/{activity_id}")
async def edit(activity_id: str, request: Request, p: Principal = Depends(require_principal)):
    _id(activity_id)
    eb = _model(EditBody, await _json_body(request))
    if not eb.wire():
        raise ApiError(422, "finance.invalid", "nothing to change")
    return await _write(request, p, "edit", activity_id, eb)


@router.delete("/{activity_id}")
async def delete(activity_id: str, request: Request, p: Principal = Depends(require_principal)):
    _id(activity_id)
    return await _write(request, p, "delete", activity_id, None)


@router.post("/{activity_id}/restore")
async def restore(activity_id: str, request: Request, p: Principal = Depends(require_principal)):
    _id(activity_id)
    return await _write(request, p, "restore", activity_id, None)


def _id(activity_id: str) -> None:
    if not ACT_RX.match(activity_id or ""):
        raise ApiError(404, "finance.not_found", "no such activity")


def capability_on() -> bool:
    return enabled()
