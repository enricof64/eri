# SPDX-License-Identifier: MPL-2.0
"""ERI Finance writes from the apps, behind a phone approval (SPEC §919).

The screens of ERI Finance read through `finance_view` (GET only). The few things a person does from them that WRITE (upload a
bank statement, link a bank, add an account that has no feed) come here, and never run on the request: each `POST` validates,
builds a card (`approvals.create_custom`, kind `finance_write`: frozen arguments, the same nonce / biometric / expiry flow as every
other sensitive action, never auto-approved, never batched) and answers `202 approval_pending`. Only the card's «Approve»
runs the executor, which calls the finance service as the CARD'S OWNER with the frozen arguments. Nothing the model says can
reach here: the routes need the person's own token.

- A statement is staged on disk (0600, `FINANCE_STAGING_DIR`, removed once the card is settled or after two hours); the card carries
  its sha256, the row count and the date range that the finance service read from it, and the executor sends the file back with
  that sha256: a different file under the same card is refused by the service.
- The bank's consent address is returned to the person ONCE, through `GET /link/{approval_id}` (held in memory, 15 minutes), and
  is never written to the approval row, a push or a log.

Off unless `FINANCE_WRITES_ENABLED` (and the screens, `FINANCE_VIEW_ENABLED`) are on.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import logging
import os
import re
import secrets
import time
from collections import defaultdict, deque
from typing import Any, Deque, Dict, Optional, Tuple

import httpx
from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, ConfigDict, Field

from .. import approvals, http, spaces
from . import view as finance_view
from ..auth import Principal
from .guard import require_finance_principal
from ..errors import ApiError

log = logging.getLogger("brain-assist.finance-writes")
router = APIRouter(prefix="/v1/finance/view")
KIND = "finance_write"
UPSTREAM = "/app/view/v1/native"
MAX_FILE = 5 * 1024 * 1024
STAGE_TTL_S = 2 * 3600.0
LINK_TTL_S = 900.0
ACCOUNT_RX = re.compile(r"^[A-Za-z0-9_.\-]{1,100}$")
FORMAT_RX = re.compile(r"^(|csv|ofx|qif)$")
_ASKED: Dict[str, Deque[float]] = defaultdict(deque)
_LINKS: Dict[str, Tuple[str, float, Dict[str, Any]]] = {}      # approval id -> (owner, expires, {url, state, valid_until})


def enabled() -> bool:
    flag = (os.environ.get("FINANCE_WRITES_ENABLED") or "").strip().lower()
    return flag in ("1", "true", "yes", "on") and finance_view.enabled()


def writes_users() -> Optional[frozenset]:
    """`FINANCE_WRITES_USERS`: comma-separated person ids allowed to use the finance writes. Unset or empty: everybody (the old
    behaviour of `FINANCE_WRITES_ENABLED`). Set: only those people; the switch stays off for everyone else."""
    raw = (os.environ.get("FINANCE_WRITES_USERS") or "").strip()
    names = frozenset(x.strip().lower() for x in raw.split(",") if x.strip())
    return names or None


def enabled_for(user: str) -> bool:
    """The writes are on for THIS person: the global switch, and the person is on the allow list when there is one."""
    if not enabled():
        return False
    allow = writes_users()
    return allow is None or str(user or "").strip().lower() in allow


def per_hour() -> int:
    try:
        return max(1, int(os.environ.get("FINANCE_WRITES_PER_HOUR", "20")))
    except ValueError:
        return 20


def staging_dir() -> str:
    return os.environ.get("FINANCE_STAGING_DIR") or os.path.join(os.path.dirname(approvals._store()) or ".", "finance_staging")


def _clean(s: Any, n: int = 80) -> str:
    return re.sub(r"[\x00-\x1f\x7f]", " ", str(s or "")).strip()[:n]


def _gate(p: Principal) -> str:
    if not enabled():
        raise ApiError(404, "finance.writes_disabled", "finance writes from the apps are not enabled on this server")
    if getattr(p, "space", None) is not None or p.unrestricted:
        raise ApiError(403, "finance.personal_only", "finance writes are asked from your own session")
    who = str(spaces.person(p) or p.user_id)
    if not enabled_for(who):
        raise ApiError(404, "finance.writes_disabled", "finance writes from the apps are not enabled for you on this server")
    q, now = _ASKED[who], time.time()
    while q and q[0] < now - 3600:
        q.popleft()
    if len(q) >= per_hour():
        raise ApiError(429, "finance.too_many", "too many finance requests this hour")
    q.append(now)
    return who


# ── the staged statement ───────────────────────────────────────────────────

def _stage_path(name: str) -> Optional[str]:
    return os.path.join(staging_dir(), name + ".bin") if re.fullmatch(r"[0-9a-f]{32}", name or "") else None


def _stage(data: bytes) -> str:
    d = staging_dir()
    os.makedirs(d, exist_ok=True, mode=0o700)
    prune()
    name = secrets.token_hex(16)
    fd = os.open(_stage_path(name) + ".tmp", os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "wb") as f:
        f.write(data)
    os.replace(_stage_path(name) + ".tmp", _stage_path(name))
    return name


def _unstage(name: str) -> None:
    p = _stage_path(name)
    if p:
        try:
            os.unlink(p)
        except OSError:
            pass


def prune(now: Optional[float] = None) -> int:
    now = now if now is not None else time.time()
    d, n = staging_dir(), 0
    if not os.path.isdir(d):
        return 0
    for f in os.listdir(d):
        p = os.path.join(d, f)
        try:
            if now - os.path.getmtime(p) > STAGE_TTL_S:
                os.unlink(p)
                n += 1
        except OSError:
            continue
    return n


# ── talking to the finance service, as the card's owner ────────────────────

def _fail_text(r: httpx.Response) -> str:
    try:
        d = r.json().get("detail")
    except ValueError:
        d = None
    return (str(d)[:200] if isinstance(d, str) and d else f"HTTP {r.status_code}")


def _card_secret() -> bytes:
    path = os.environ.get("FINANCE_CARD_SECRET_FILE", "").strip()
    if path:
        try:
            with open(path, encoding="utf-8") as fh:
                return fh.read().strip().encode()
        except OSError:
            return b""
    return os.environ.get("FINANCE_CARD_SECRET", "").strip().encode()


def card_proof(owner: str, operation: str, args: Dict[str, Any]) -> str:
    """The proof, for the finance service, that this write is an APPROVED card of `owner` (HMAC over the person, the operation and the frozen
    arguments, key `FINANCE_CARD_SECRET`; the same recipe as the service's `plan/cardproof.py`). Empty without a key: the service then
    refuses the write as a card instead of trusting `via: card`."""
    key = _card_secret()
    if not key:
        return ""
    ts = int(time.time())
    body = json.dumps(args, sort_keys=True, separators=(",", ":"), ensure_ascii=True, default=str)
    msg = f"v1\n{owner}\n{operation}\n{ts}\n{body}".encode()
    return f"{ts}.{hmac.new(key, msg, hashlib.sha256).hexdigest()}"


async def _send(owner: str, path: str, *, params: Optional[Dict[str, str]] = None, json_body: Optional[Dict[str, Any]] = None,
                content: Optional[bytes] = None, proof: str = "") -> Dict[str, Any]:
    """One call to the finance service with `owner`'s identity. Raises ApiError (requests) or `_Refused` via the caller."""
    base, headers = await finance_view.target_for(owner)
    try:
        r = await http.client().request("POST", base + UPSTREAM + path, params=params, json=json_body, content=content,
                                        headers={"Accept": "application/json", **headers, **({"X-Finance-Card-Proof": proof} if proof else {})}, timeout=60.0)
    except httpx.TimeoutException:
        raise ApiError(504, "finance.timeout", "ERI Finance did not answer in time")
    except httpx.HTTPError as e:
        raise ApiError(502, "finance.provider_error", f"ERI Finance unreachable ({type(e).__name__})")
    if r.status_code >= 400:
        d = _fail_text(r)
        code = 422 if r.status_code in (400, 409, 413, 422) else 404 if r.status_code == 404 else 502
        raise ApiError(code, "finance.invalid" if code == 422 else "finance.not_found" if code == 404 else "finance.provider_error", d)
    try:
        out = r.json()
    except ValueError:
        raise ApiError(502, "finance.provider_error", "unreadable answer from ERI Finance")
    return out if isinstance(out, dict) else {}


async def _card(p: Principal, who: str, op: str, label: str, arg: str, payload: Dict[str, Any], title: str, body: str) -> Dict[str, Any]:
    pl = {"op": op, "owner": who, **payload}
    res = await approvals.create_custom(p, {"channel": "finance"}, None, KIND, op, arg, label, pl, title, body, "finance")
    if res.get("status") not in ("created", "duplicate"):            # `undelivered`: no phone got the push, the request was cancelled
        if "staged" in payload:
            _unstage(payload["staged"])
        raise ApiError(503, "finance.approval_unavailable",
                       f"cannot ask for the approval ({res.get('status')}: {res.get('reason') or res.get('error') or ''})"[:200])
    return {"status": "approval_pending", "approval_id": res["row"]["id"]}


# ── routes ─────────────────────────────────────────────────────────────────

def statement_totals(chk: Dict[str, Any]) -> str:
    """One sentence for the approval card: how many movements, what comes in, what goes out, the largest one. Numbers from the finance service only."""
    def num(k: str) -> Optional[float]:
        v = chk.get(k)
        return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else None
    tin, tout, big = num("total_in"), num("total_out"), num("largest")
    if tin is None or tout is None:
        return ""
    cur = _clean(chk.get("currency"), 3)
    unit = f" {cur}" if cur else ""
    return f" It holds {int(chk.get('rows') or 0)} movement(s): {tin:,.2f}{unit} in, {tout:,.2f}{unit} out" + (f", the largest {big:,.2f}{unit}" if big else "") + "."


@router.post("/statement", status_code=202)
async def upload_statement(request: Request, account: str, format: str = "", filename: str = "",
                           p: Principal = Depends(require_finance_principal)):
    """Body = the file (raw bytes). The finance service reads it first (nothing is written): what it finds is on the card."""
    who = _gate(p)
    if not ACCOUNT_RX.match(account or "") or not FORMAT_RX.match(format or ""):
        raise ApiError(422, "finance.invalid", "account or format: invalid")
    n = request.headers.get("content-length")
    if n and n.isdigit() and int(n) > MAX_FILE:
        raise ApiError(413, "finance.too_large", "the statement file is larger than 5 MB")
    data = await request.body()
    if not data or len(data) > MAX_FILE:
        raise ApiError(413 if data else 422, "finance.invalid", "the statement file is empty or larger than 5 MB")
    chk = await _send(who, "/statement/check", params={"account": account, "format": format}, content=data)
    sha = hashlib.sha256(data).hexdigest()
    if chk.get("sha256") != sha:
        raise ApiError(502, "finance.provider_error", "ERI Finance read a different file")
    name = _stage(data)
    fname = _clean(filename, 80) or "statement"
    rows, first, last = int(chk.get("rows") or 0), chk.get("first"), chk.get("last")
    acct_name = _clean(chk.get("account_name"), 60)
    span = f" from {first} to {last}" if first and last else ""
    out = await _card(
        p, who, "import_statement", f"Statement: {fname}", account,
        {"account": account, "format": _clean(chk.get("format"), 4), "sha256": sha, "size": len(data), "staged": name,
         "filename": fname, "rows": rows},
        f"Import {rows} movement{'s' if rows != 1 else ''} into «{acct_name}»?",
        f"File «{fname}» ({len(data) // 1024 + 1} KB){span}.{statement_totals(chk)} Movements already in the account are skipped, so importing the "
        "same file twice never counts one twice. Nothing else is read or changed.")
    out["preview"] = {"account_name": acct_name, "format": chk.get("format"), "rows": rows, "first": first, "last": last,
                      "errors": chk.get("errors"), "balance_in_file": chk.get("balance_in_file")}
    return out


PROVIDER_RX = re.compile(r"^[a-z][a-z0-9_]{0,39}$")
SESSION_RX = re.compile(r"^[A-Za-z0-9_\-]{1,100}$")


class StartIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    institution_id: str = Field(min_length=1, max_length=120)
    country: str = Field(min_length=2, max_length=2)
    provider: Optional[str] = Field(default=None, max_length=40)       # this link only; default = the operator's


class AdoptIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    institution_id: str = Field(default="", max_length=120)
    provider: str = Field(default="enable_banking", max_length=40)


class CompleteIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    # Enable Banking sends `state` + `code`; Powens sends `connection_id` and may not echo `state`: any one of code / connection_id
    state: Optional[str] = Field(default=None, min_length=8, max_length=200)
    code: Optional[str] = Field(default=None, min_length=1, max_length=2000)
    connection_id: Optional[str] = Field(default=None, min_length=1, max_length=100)


class AccountIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=60)
    kind: str = "bank"
    currency: str = Field(default="EUR", min_length=3, max_length=3)
    balance: Optional[float] = None


@router.post("/link/start", status_code=202)
async def link_start(body: StartIn, p: Principal = Depends(require_finance_principal)):
    who = _gate(p)
    if body.provider is not None and not PROVIDER_RX.match(body.provider):
        raise ApiError(422, "finance.invalid", "provider: invalid")
    bank = _clean(body.institution_id.partition(":")[2] or body.institution_id, 60)
    pl: Dict[str, Any] = {"institution_id": body.institution_id, "country": body.country.upper()}
    if body.provider:
        pl["provider"] = body.provider
    return await _card(p, who, "start_link", f"Link a bank: {bank}", body.institution_id[:120], pl,
                       f"Link «{bank}» to ERI Finance?",
                       "You will be sent to your bank's own page to give consent: ERI never sees your bank credentials. "
                       "The link ends when the bank's consent ends. Some banks allow only one authorisation per person: for those ERI "
                       "refuses a new consent (it would end the live one) and tells you why instead.")


@router.post("/link/complete", status_code=202)
async def link_complete(body: CompleteIn, p: Principal = Depends(require_finance_principal)):
    who = _gate(p)
    if not (body.code or body.connection_id) or (body.connection_id and not SESSION_RX.match(body.connection_id)):
        raise ApiError(422, "finance.invalid", "the bank's answer needs a code or a connection id")
    pl = {k: v for k, v in (("state", body.state), ("code", body.code), ("connection_id", body.connection_id)) if v}
    return await _card(p, who, "complete_link", "Finish linking a bank", (body.state or body.connection_id or "")[:100], pl,
                       "Finish linking your bank?",
                       "You gave consent at your bank. The accounts it shares become yours in ERI Finance and their "
                       "movements are read from now on. Only your own accounts are added.")


@router.post("/connections/{session_id}/adopt", status_code=202)
async def adopt_session(session_id: str, body: AdoptIn, p: Principal = Depends(require_finance_principal)):
    """Takes over a bank session that already exists (no new consent). A card first: it changes which accounts ERI reads."""
    who = _gate(p)
    if not SESSION_RX.match(session_id) or not PROVIDER_RX.match(body.provider):
        raise ApiError(422, "finance.invalid", "session id or provider: invalid")
    return await _card(p, who, "adopt_session", "Adopt an existing bank session", session_id[:100],
                       {"session_id": session_id, "institution_id": body.institution_id, "provider": body.provider},
                       "Use your existing bank connection?",
                       "ERI Finance takes over the bank authorisation you already gave, so you are not sent to your bank again. "
                       "The accounts it shares become yours in ERI Finance. Only your own accounts are added.")


CONNECTION_REF_RX = re.compile(r"^[0-9a-f]{12}$")


class SyncIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    account: str = Field(default="", max_length=100)         # an account id of the caller's (its whole bank connection is synced); empty = every one of theirs


class RemoveIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    ref: str = Field(min_length=12, max_length=12)           # the opaque handle of `native/connections`, never a provider session id


def _deferred_words(items: Any) -> str:
    parts = []
    for d in list(items or [])[:6]:
        when = f" (again after {_clean(d.get('next_allowed'), 40)})" if d.get("next_allowed") else ""
        parts.append(f"{_clean(d.get('where'), 60) or 'bank'}: {_clean(d.get('message'), 160)}{when}")
    return "; ".join(parts)


@router.post("/sync", status_code=202)
async def sync_now(body: SyncIn, p: Principal = Depends(require_finance_principal)):
    """Sync now (the Connections page). The dry run of the call guard comes FIRST and costs no bank call: with no call left today (or a
    bank that answered 429, a consent that is over) the answer is an honest 409 and NO card is made; otherwise a card says how many calls it will use."""
    who = _gate(p)
    if body.account and not ACCOUNT_RX.match(body.account):
        raise ApiError(422, "finance.invalid", "account: invalid")
    plan = await _send(who, "/sync/check", json_body={"account": body.account})
    n = int(plan.get("planned_calls") or 0)
    if n <= 0:
        why = _deferred_words(plan.get("deferred")) or "there is nothing to fetch now"
        raise ApiError(409, "finance.sync_deferred", "Not synced, and no bank call was made: " + why + ".")
    return await _card(p, who, "sync_connection", "Sync bank now", body.account[:100] or "all", {"account": body.account},
                       "Fetch your latest bank movements now?",
                       f"ERI will ask your bank for new movements: about {n} request(s) within today's allowance. "
                       f"Scope: {_clean(plan.get('scope'), 120) or 'your bank connections'}. A sync already done today is never repeated, "
                       "and no bank is asked more often than its limit.")


@router.post("/connections/remove", status_code=202)
async def remove_connection(body: RemoveIn, p: Principal = Depends(require_finance_principal)):
    """Stop a bank feed (the Connections page). A card first; the accounts and their movements stay."""
    who = _gate(p)
    if not CONNECTION_REF_RX.match(body.ref):
        raise ApiError(422, "finance.invalid", "ref: invalid")
    shown = await finance_view._call(p, "native/connections", {})
    row = next((c for c in shown.get("connections") or [] if c.get("ref") == body.ref), None)
    if row is None:
        raise ApiError(404, "finance.not_found", "no such bank connection")
    bank = _clean(row.get("bank"), 60) or "this bank"
    return await _card(p, who, "remove_connection", f"Remove bank connection: {bank}", body.ref, {"ref": body.ref},
                       f"Remove the connection to «{bank}»?",
                       "ERI stops asking this bank for movements. Your accounts and every movement already in ERI Finance stay, and you can "
                       "keep adding movements from statement files. The consent you gave is not cancelled at the bank: it simply ends on its "
                       "own date, and you can revoke it in your bank's own app. To read this bank again you link it anew.")


@router.post("/accounts", status_code=202)
async def add_account(body: AccountIn, p: Principal = Depends(require_finance_principal)):
    who = _gate(p)
    name = _clean(body.name, 60)
    if not name:
        raise ApiError(422, "finance.invalid", "an account needs a name")
    return await _card(p, who, "add_account", f"Account: {name}", name,
                       {"name": name, "kind": body.kind, "currency": body.currency.upper(), "balance": body.balance},
                       f"Add the account «{name}»?",
                       "An account with no bank feed, for statement files you upload. It is yours alone.")


class PlanIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    operation: str = Field(max_length=40)
    args: Dict[str, Any] = Field(default_factory=dict)


@router.post("/plan/prepare")
async def plan_prepare(body: PlanIn, p: Principal = Depends(require_finance_principal)):
    """The person's own screen asks what a plan change would do (validation, current revision, a safe preview). Writes nothing."""
    if body.operation not in SCREEN_PLAN_OPS and body.operation != "transfer_reject":
        raise ApiError(422, "finance.invalid", "unknown operation")
    return await finance_view._call(p, "native/plan/prepare", {}, "POST", {"operation": body.operation, "args": body.args, "via": "screen"})


@router.post("/plan/write")
async def plan_write(body: PlanIn, p: Principal = Depends(require_finance_principal)):
    """A DIRECT edit of the person's own plan data from their own screen (SPEC 943.11): audited and undoable by the domain, not a card.
    The agent never uses this route (it asks a card); a person who requires cards for every change is refused by the service (403)."""
    if body.operation not in SCREEN_PLAN_OPS and body.operation != "transfer_reject":
        raise ApiError(422, "finance.invalid", "unknown operation")
    _gate(p)
    return await finance_view._call(p, "native/plan/write", {}, "POST", {"operation": body.operation, "args": body.args, "via": "screen"})


# The books (docs/dev/eri-finance-settings.md): the person's own accounts, securities, categories and attribution. Screens only, never a card:
# the proxy knows the operations by name (an unknown one is refused here, before the finance service), per person, through the caller's identity.
BOOKS_OPS = ("account_create", "account_update", "account_archive", "account_restore", "security_create", "security_map", "security_link",
             "security_unlink", "security_reject", "sale_match", "sale_unmatch", "category_create", "category_move", "category_archive", "classify_run", "suggestion_accept",
             "suggestion_reject", "auto_undo", "auto_keep", "attribution_set", "attribution_reset", "attribution_propose", "attribution_respond", "attribution_revoke")


@router.post("/books/prepare")
async def books_prepare(body: PlanIn, p: Principal = Depends(require_finance_principal)):
    """The person's own screen asks what a books change would do (validation, current revision, a safe preview). Writes nothing."""
    if body.operation not in BOOKS_OPS:
        raise ApiError(422, "finance.invalid", "unknown operation")
    return await finance_view._call(p, "books/prepare", {}, "POST", {"operation": body.operation, "args": body.args, "via": "screen"})


@router.post("/books/write")
async def books_write(body: PlanIn, p: Principal = Depends(require_finance_principal)):
    """A DIRECT edit of the person's own books from their own screen: audited by name, undoable by the domain. The agent never uses this route."""
    if body.operation not in BOOKS_OPS:
        raise ApiError(422, "finance.invalid", "unknown operation")
    _gate(p)
    return await finance_view._call(p, "books/write", {}, "POST", {"operation": body.operation, "args": body.args, "via": "screen"})


@router.post("/assets/prepare")
async def assets_prepare(body: PlanIn, p: Principal = Depends(require_finance_principal)):
    """The person's own screen asks what an assets change would do (validation, current revision, a safe preview). Writes nothing."""
    if body.operation not in ASSET_OPS:
        raise ApiError(422, "finance.invalid", "unknown operation")
    return await finance_view._call(p, "native/assets/prepare", {}, "POST", {"operation": body.operation, "args": body.args, "via": "screen"})


@router.post("/assets/write")
async def assets_write(body: PlanIn, p: Principal = Depends(require_finance_principal)):
    """A DIRECT edit of the person's own assets from their own screen (SPEC 922.8): the agent never uses this route (it asks a card)."""
    if body.operation not in ASSET_OPS:
        raise ApiError(422, "finance.invalid", "unknown operation")
    _gate(p)
    return await finance_view._call(p, "native/assets/write", {}, "POST", {"operation": body.operation, "args": body.args, "via": "screen"})


@router.put("/plan/setting")
async def plan_setting(body: Dict[str, Any], p: Principal = Depends(require_finance_principal)):
    """The person's own plan switches (on/off, web lookup allowed, cards required): their Finance setup screen."""
    if getattr(p, "space", None) is not None or p.unrestricted:
        raise ApiError(403, "finance.personal_only", "plan settings are changed from your own session")
    return await finance_view._call(p, "native/plan/setting", {}, "PUT", body)


@router.get("/link/{approval_id}")
async def link_address(approval_id: str, p: Principal = Depends(require_finance_principal)):
    """The bank's consent address of an approved `start_link`, once. 404 when it was already read, expired, or is not yours."""
    if not enabled_for(str(spaces.person(p) or p.user_id)):
        raise ApiError(404, "finance.writes_disabled", "finance writes from the apps are not enabled on this server")
    now = time.time()
    for k in [k for k, v in _LINKS.items() if v[1] < now]:
        _LINKS.pop(k, None)
    got = _LINKS.get(approval_id)
    if got is None or got[0] != str(spaces.person(p) or p.user_id):
        raise ApiError(404, "finance.not_found", "no pending bank address for this request")
    _LINKS.pop(approval_id, None)
    return got[2]


# ── what the approval runs ─────────────────────────────────────────────────

# SPEC 942.8.2: the five approved writes of the native portfolio. The card is made by the agent tools of `finance_portfolio_tools`; this
# executor sends the FROZEN arguments to the finance service as the card's owner, which validates them again and re-checks ownership.
PORTFOLIO_OPS = ("finance_activity_create", "finance_activity_supersede", "finance_quote_set", "finance_instrument_map",
                 "finance_cost_basis_set", "finance_order_record")
_PORTFOLIO_DONE = {"finance_activity_create": "The activity is recorded.", "finance_activity_supersede": "The correction is recorded.",
                   "finance_quote_set": "The quote is saved.", "finance_instrument_map": "The identifier is mapped.",
                   "finance_cost_basis_set": "The cost-basis method is set; the account is recomputed.",
                   "finance_order_record": "The order is recorded."}
# SPEC 943.10: the approved writes of the plan layer (transfers, limits, rules, merchants, subscriptions). The card is made by
# `finance_plan_tools` after the finance service validated the request (`native/plan/prepare`) and froze its revision (`rev`); this
# executor sends the FROZEN arguments back and the service refuses (409) when the data moved since.
TRANSFER_OPS = ("transfer_link", "transfer_unlink", "transfer_mark_external", "transfer_rule_set", "transfer_confirm_queue", "transfer_auto_set")
PLAN_WRITE_OPS = ("limit_set", "limit_archive", "rollover_set", "limits_apply_suggested", "plan_setting_set")
RULE_OPS = ("rule_add", "rule_update", "rule_delete", "category_set", "category_apply_batch", "merchant_define", "merchant_alias_delete",
            "subscription_set")
PLAN_OPS = TRANSFER_OPS + PLAN_WRITE_OPS + RULE_OPS
# docs/dev/eri-finance-cashflow.md: the person's OWN edits of the cash-flow layer from the screens (account roles, own-transfer pairs, occurrences, recurring
# items, reserves, earmarks, goal contribution, debt terms). Screens only for now: the agent has no tool for them, so they are not in PLAN_OPS (the card
# executor and the agent tools keep their list). The finance service validates each one again and gates it on the cash-flow flags and the person's switch.
CASHFLOW_OPS = ("role_set", "role_clear", "income_confirm", "income_clear", "pair_confirm", "pair_clear", "occurrence_set", "recurring_set", "reserve_set",
                "earmark_set", "goal_contribution_set", "debt_terms_set", "allocation_set", "allocation_reduce", "activity_create", "activity_category_set",
                "activity_assign", "activity_unassign", "activity_rule_set", "activity_rule_clear", "activity_tax_set", "credit_mark")
SCREEN_PLAN_OPS = PLAN_OPS + CASHFLOW_OPS
# docs/dev/eri-finance-cashflow.md CF12: the cash-flow ops the AGENT may propose as a card (`finance_cashflow_write`, registered only while
# `FINANCE_CASHFLOW_AGENT_ENABLED` is on). Left to the screens on purpose: `role_set`/`role_clear` (they decide which accounts are the personal pool),
# `income_*`, `pair_*` (the transfers tool owns pairing) and `debt_terms_set` (a screen that only knows the minimum would overwrite the debt record).
CASHFLOW_AGENT_OPS = ("reserve_set", "earmark_set", "occurrence_set", "recurring_set", "goal_contribution_set", "alert_snooze", "allocation_set",
                      "allocation_reduce")


def cashflow_agent_enabled() -> bool:
    return (os.environ.get("FINANCE_CASHFLOW_AGENT_ENABLED") or "").strip().lower() in ("1", "true", "yes", "on")


# SPEC 922.8: the approved writes of the assets («Beni») layer, `native/assets/{prepare,write}` on the finance service. The agent proposes the
# first six (`finance_asset_write`); the screens may use all of them for the person's own direct edits.
ASSET_AGENT_OPS = ("asset_create", "asset_set_value", "asset_link_transaction", "asset_link_document", "asset_link_liability", "asset_accept_estimate")
# SPEC 926.4: participations and companies. Same two routes, same executor; the service refuses these unless FINANCE_ENTITIES_ENABLED. The agent tool
# (`finance_entity_write`) exists only while that flag is on in this process; the AGENT proposes the first five, the screens may use all of them.
ENTITY_AGENT_OPS = ("entity_create", "shareholder_set", "stake_create", "stake_set_value", "shareholder_loan_set")
ENTITY_OPS = ENTITY_AGENT_OPS + ("entity_update", "entity_delete", "entity_invite", "entity_accept", "entity_leave", "stake_net_equity_estimate",
                                 "stake_link_transaction", "entity_hold")
ASSET_OPS = ASSET_AGENT_OPS + ("asset_update", "asset_delete", "asset_ignore_estimate", "asset_liability_terms", "asset_account_default",
                               "asset_rule_set", "asset_confirm_links", "asset_link_project", "asset_confirm_payment", "asset_estimate_setting",
                               "asset_refresh_estimates") + ENTITY_OPS
_OPS = ("import_statement", "start_link", "complete_link", "add_account", "adopt_session", "sync_connection", "remove_connection") + PORTFOLIO_OPS + PLAN_OPS + CASHFLOW_AGENT_OPS + ASSET_OPS


async def execute_approved(row: Dict[str, Any]) -> Tuple[bool, str, str]:
    label = str(row.get("label") or "Finance")
    try:
        pl = json.loads(row.get("payload") or "{}")
    except ValueError:
        return False, f"Not done: {label}", "the request is unreadable"
    owner, op = str(row.get("owner") or ""), pl.get("op")
    if op not in _OPS or not owner or str(pl.get("owner")) != owner:
        return False, f"Not done: {label}", "the request does not belong to its requester"
    if not enabled_for(owner):
        return False, f"Not done: {label}", "finance writes are not enabled on this server"
    try:
        if op in PORTFOLIO_OPS:
            args = pl.get("args")
            if not isinstance(args, dict):
                return False, f"Not done: {label}", "the request is unreadable"
            await _send(owner, "/portfolio/write", json_body={"operation": op, "args": args})
            return True, f"Done: {label}", _PORTFOLIO_DONE[op]
        if op in ASSET_OPS:
            args = pl.get("args")
            if not isinstance(args, dict):
                return False, f"Not done: {label}", "the request is unreadable"
            r = await _send(owner, "/assets/write", json_body={"operation": op, "args": args, "via": "card"})
            return True, f"Done: {label}", str(r.get("message") or "Done.")[:200]
        if op in PLAN_OPS or op in CASHFLOW_AGENT_OPS:
            if op in CASHFLOW_AGENT_OPS and not cashflow_agent_enabled():
                return False, f"Not done: {label}", "the cash-flow agent surface is not enabled on this server"
            args = pl.get("args")
            if not isinstance(args, dict):
                return False, f"Not done: {label}", "the request is unreadable"
            r = await _send(owner, "/plan/write", json_body={"operation": op, "args": args, "via": "card"}, proof=card_proof(owner, op, args))
            return True, f"Done: {label}", str(r.get("message") or "Done.")[:200]
        if op == "import_statement":
            path = _stage_path(str(pl.get("staged") or ""))
            try:
                with open(path or os.devnull, "rb") as f:
                    data = f.read()
            except OSError:
                return False, f"Not imported: {label}", "the file is no longer here: upload it again"
            if hashlib.sha256(data).hexdigest() != pl.get("sha256"):
                return False, f"Not imported: {label}", "the file changed after the approval: nothing was imported"
            r = await _send(owner, "/statement", params={"account": str(pl["account"]), "sha256": str(pl["sha256"]),
                                                         "format": str(pl.get("format") or "")}, content=data)
            return True, f"Imported: {label}", (f"{r.get('inserted', 0)} new movement(s), {r.get('already_there', 0)} already there"
                                                 + (f", {len(r.get('errors') or [])} line(s) skipped" if r.get("errors") else "") + ".")
        if op == "start_link":
            r = await _send(owner, "/link/start", json_body={k: pl[k] for k in ("institution_id", "country", "provider") if pl.get(k)})
            _LINKS[str(row["id"])] = (owner, time.time() + LINK_TTL_S,
                                      {"url": r.get("url"), "state": r.get("state"), "provider": r.get("provider"),
                                       "valid_until": r.get("valid_until")})
            return True, f"Ready: {label}", "Open the bank's page from ERI Finance to give your consent."
        if op == "complete_link":
            r = await _send(owner, "/link/complete", json_body={k: pl[k] for k in ("state", "code", "connection_id") if pl.get(k)})
            n = len(r.get("accounts") or [])
            return True, f"Linked: {r.get('institution') or 'bank'}", f"{n} account(s) added to ERI Finance."
        if op == "sync_connection":
            r = await _send(owner, "/sync", json_body={"account": str(pl.get("account") or "")})
            msg = f"{int(r.get('inserted') or 0)} new movement(s), {int(r.get('calls') or 0)} bank request(s)."
            if r.get("deferred"):
                msg += " Left for later: " + _deferred_words(r["deferred"]) + "."
            if r.get("expired"):
                msg += " The consent is over for: " + ", ".join(_clean(x, 40) for x in r["expired"][:4]) + ": link the bank again."
            if r.get("errors"):
                msg += f" {len(r['errors'])} bank error(s); the Connections page says which."
            return (not r.get("errors") or bool(r.get("inserted"))), f"Synced: {label}", msg
        if op == "remove_connection":
            ref = str(pl.get("ref") or "")
            if not CONNECTION_REF_RX.match(ref):
                return False, f"Not done: {label}", "the request is not valid"
            r = await _send(owner, "/connections/remove", json_body={"ref": ref})
            return True, f"Removed: {label}", f"The bank feed is stopped; {int(r.get('accounts_kept') or 0)} account(s) and their movements stay."
        if op == "adopt_session":
            r = await _send(owner, f"/connections/{pl['session_id']}/adopt",
                            json_body={"institution_id": pl.get("institution_id") or "", "provider": pl.get("provider") or "enable_banking"})
            n = len(r.get("accounts") or [])
            return True, f"Adopted: {r.get('institution') or 'bank'}", f"{n} account(s) added to ERI Finance."
        r = await _send(owner, "/accounts", json_body={k: pl[k] for k in ("name", "kind", "currency", "balance")})
        return True, f"Added: {label}", "The account is ready for statement files."
    except ApiError as e:
        return False, f"Not done: {label}", str(getattr(e, "message", e))[:200]


async def _cleanup(row: Dict[str, Any]) -> None:
    """A settled request (executed, failed, denied, expired) leaves nothing staged, and its secrets leave the row's payload."""
    try:
        pl = json.loads(row.get("payload") or "{}")
    except ValueError:
        return
    if pl.get("staged"):
        _unstage(str(pl["staged"]))
    if row.get("status") != "pending" and pl.get("op") == "complete_link" and any(k in pl for k in ("code", "state", "connection_id")):
        for k in ("code", "state", "connection_id"):
            if k in pl:
                pl[k] = "(used)"
        approvals._write("UPDATE approvals SET payload=? WHERE id=?", (json.dumps(pl, ensure_ascii=False, sort_keys=True), row["id"]))


approvals.register_executor(KIND, execute_approved)
approvals.register_deny_handler(KIND, _cleanup)
approvals.register_outcome_handler(KIND, _cleanup)
