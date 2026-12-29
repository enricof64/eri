# SPDX-License-Identifier: MPL-2.0
"""Enable Banking (https://enablebanking.com) as a `BankFeedProvider` (SPEC §904).

This is the logic the host's n8n workflow ran (pull PSD2 data with the
application's signed token) moved into ERI. The calls and field names follow
Enable Banking's public API reference (`/aspsps`, `/auth`, `/sessions`,
`/accounts/{uid}/balances|transactions`); they are exercised in the tests against a fake transport, NOT against
the live service from this repository's CI.

Credentials, as host files (never in the repository):
- `FINANCE_EB_APP_ID` or `FINANCE_EB_APP_ID_FILE`: the application id (the `kid` of the token);
- `FINANCE_EB_KEY_FILE`: the application's RSA private key (PEM).
The terms of the free tier limit it to personal use of private individuals, sandbox and evaluation.
"""
from __future__ import annotations

import base64
import json
import re
import time
from datetime import date, datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Tuple

import httpx

from .model import Connection, ConsentStart, FeedAccount, FeedBalance, FeedTransaction, Institution
from urllib.parse import quote

from .providers import (AdoptionError, BankFeedProvider, BudgetExceeded, ConsentExpired, NotConfigured, ProviderError, RateLimited,
                        RawFeedRow, RevokeError, register, secret)

_ENUM = re.compile(r"^[A-Z][A-Z0-9_]{2,48}$")
BASE_URL = "https://api.enablebanking.com"
MAX_PAGES = 60


def _b64(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).decode().rstrip("=")


def make_jwt(app_id: str, private_pem: str, now: float, ttl: int = 3600) -> str:
    """RS256 token as Enable Banking expects it: iss/aud fixed, `kid` = application id."""
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import padding

    header = {"typ": "JWT", "alg": "RS256", "kid": app_id}
    payload = {"iss": "enablebanking.com", "aud": "api.enablebanking.com", "iat": int(now), "exp": int(now) + ttl}
    signing = _b64(json.dumps(header, separators=(",", ":")).encode()) + "." + \
        _b64(json.dumps(payload, separators=(",", ":")).encode())
    try:
        key = serialization.load_pem_private_key(private_pem.encode(), password=None)
    except Exception as e:  # noqa: BLE001 - never echo the key
        raise NotConfigured("the Enable Banking private key is not a valid PEM key") from e
    sig = key.sign(signing.encode(), padding.PKCS1v15(), hashes.SHA256())
    return signing + "." + _b64(sig)


def _with_status(e: ProviderError, status: int) -> ProviderError:
    e.status = status                                # the HTTP status, for the callers that map it (session adoption)
    return e


def _retry_after(r: "httpx.Response") -> Optional[int]:
    try:
        v = int(float(r.headers.get("retry-after", "")))
    except (TypeError, ValueError):
        return None
    return v if v > 0 else None


def _iso(d: datetime) -> str:
    return d.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000000Z")


def _parse_dt(s: Any) -> Optional[datetime]:
    if not s:
        return None
    try:
        return datetime.fromisoformat(str(s).replace("Z", "+00:00"))
    except ValueError:
        return None


def _parse_day(s: Any) -> Optional[date]:
    try:
        return date.fromisoformat(str(s)[:10]) if s else None
    except ValueError:
        return None


class EnableBankingProvider(BankFeedProvider):
    id = "enable_banking"
    # `entry_reference` is the bank's own reference and some banks reissue it: not trusted as an identity by the raw
    # ledger until measured against the live service; the fingerprint tiers carry the dedup (SPEC §925.2)
    id_stability = "session"
    raw_version = "eb-1"
    caps = {"institutions": True, "consent": True, "transactions": True, "balances": True, "logos": True}
    supports_resume = True       # `transactions` / `raw_transactions` take a `progress` dict (the continuation key), see BankFeedProvider
    paged_gate = True            # `_call` asks the call guard before EVERY request (pages, pending pass), SPEC §932

    def __init__(self, app_id: str, private_pem: str, base_url: str = BASE_URL,
                 client: Optional[httpx.AsyncClient] = None, clock=time.time,
                 psu_headers: Optional[Dict[str, str]] = None):
        if not app_id or not private_pem:
            raise NotConfigured("Enable Banking needs FINANCE_EB_APP_ID and FINANCE_EB_KEY_FILE")
        self.app_id, self._pem, self.base = app_id, private_pem, base_url.rstrip("/")
        self._client = client or httpx.AsyncClient(timeout=30)
        self._own = client is None
        self._clock = clock
        # `Psu-*` headers say «the person is present» and lift the bank's background cap. ONLY an explicit user action may
        # set them (a future «refresh now»); the factory and the sync job never do, so a scheduled run is always background.
        self._psu = {k: v for k, v in (psu_headers or {}).items() if k.lower().startswith("psu-")}

    async def aclose(self) -> None:
        if self._own:
            await self._client.aclose()

    # ── transport ───────────────────────────────────────────────────────────
    async def _call(self, method: str, path: str, params: Optional[Dict[str, Any]] = None,
                    body: Optional[Dict[str, Any]] = None, endpoint: str = "") -> Dict[str, Any]:
        """`endpoint` (transactions | pending | balances | details | session) puts the request under the call guard."""
        if endpoint:
            await self.gate_call(endpoint)           # reserves BEFORE the request: a crash cannot hide a call
        token = make_jwt(self.app_id, self._pem, self._clock())
        try:
            r = await self._client.request(method, self.base + path, params=params, json=body,
                                           headers={"Authorization": "Bearer " + token, **self._psu})
        except httpx.HTTPError as e:
            if endpoint and self.gate is not None:
                await self.gate.after(endpoint, 0)
            raise ProviderError(f"Enable Banking unreachable ({type(e).__name__})") from None
        if endpoint and self.gate is not None:
            await self.gate.after(endpoint, r.status_code, _retry_after(r))
        if r.status_code >= 400:
            text = ""                                 # read only to classify; it never reaches an exception message
            enum = ""                                 # the documented `error` enum (WRONG_TRANSACTIONS_PERIOD...): a code, safe to keep
            try:
                d = r.json()
                text = str(d.get("error") or d.get("message") or "")[:120]
                enum = str(d.get("error") or "")
            except (ValueError, AttributeError):
                pass
            if r.status_code == 429:
                raise _with_status(RateLimited("Enable Banking rate limit: try again later", _retry_after(r)), 429)
            if r.status_code in (401, 403) and ("expired" in text.lower() or "session" in text.lower()):
                raise _with_status(ConsentExpired("the consent is over: link the bank again"), r.status_code)
            err = _with_status(ProviderError(f"Enable Banking answered {r.status_code}"), r.status_code)
            err.endpoint = endpoint or None
            err.detail = enum if _ENUM.match(enum) else None
            raise err
        if not r.content:                             # a successful DELETE answers 204 with no body
            return {}
        try:
            d = r.json()
        except ValueError:
            raise ProviderError("Enable Banking answered something that is not JSON") from None
        return d if isinstance(d, dict) else {}

    # ── interface ───────────────────────────────────────────────────────────
    async def institutions(self, country: str) -> List[Institution]:
        c = (country or "").upper()
        d = await self._call("GET", "/aspsps", params={"country": c})
        out = []
        for a in d.get("aspsps") or []:
            name = str(a.get("name") or "").strip()
            if not name:
                continue
            mv = a.get("maximum_consent_validity")
            out.append(Institution(id=f"{a.get('country') or c}:{name}", name=name, country=str(a.get("country") or c),
                                   provider=self.id, logo_url=str(a.get("logo") or ""),
                                   max_consent_days=int(mv) // 86400 if isinstance(mv, (int, float)) and mv else None))
        return out

    async def start_consent(self, institution_id: str, country: str, redirect_url: str, state: str,
                            valid_days: int) -> ConsentStart:
        cc, _, name = institution_id.partition(":")
        if not name:
            cc, name = (country or "").upper(), institution_id
        until = datetime.now(timezone.utc) + timedelta(days=max(1, min(int(valid_days), 180)))
        d = await self._call("POST", "/auth", body={
            "access": {"valid_until": _iso(until)}, "aspsp": {"name": name, "country": cc}, "state": state,
            "redirect_url": redirect_url, "psu_type": "personal"})
        url = str(d.get("url") or "")
        if not url:
            raise ProviderError("Enable Banking did not return the consent address")
        return ConsentStart(url=url, state=state, valid_until=until)

    async def complete_consent(self, code: str, person: str) -> Tuple[Connection, List[FeedAccount]]:
        d = await self._call("POST", "/sessions", body={"code": code})
        sid = str(d.get("session_id") or "")
        if not sid:
            raise ProviderError("Enable Banking did not return a session")
        asp = d.get("aspsp") or {}
        accs, _ = self._accounts(d.get("accounts") or [])
        conn = Connection(id=sid, provider=self.id, institution_id=f"{asp.get('country', '')}:{asp.get('name', '')}",
                          institution_name=str(asp.get("name") or ""), person=person,
                          consent_expires_at=_parse_dt((d.get("access") or {}).get("valid_until")),
                          last_ok_at=datetime.now(timezone.utc))
        return conn, accs

    @staticmethod
    def _accounts(items: List[Any]) -> Tuple[List[FeedAccount], Dict[str, str]]:
        """Accounts from a session answer: objects (POST /sessions, accounts_data) or bare uids (GET /sessions `accounts`).
        Also {uid: identification_hash} when the bank's answer carries it. The full number is never kept: last four only."""
        accs, hashes = [], {}
        for a in items:
            if isinstance(a, str):
                a = {"uid": a}
            if not isinstance(a, dict):
                continue
            uid = str(a.get("uid") or "")
            if not uid:
                continue
            ident = a.get("account_id") or {}
            iban = str(ident.get("iban") or ident.get("other") or "") if isinstance(ident, dict) else ""
            accs.append(FeedAccount(uid=uid, name=str(a.get("name") or a.get("product") or "Account")[:60],
                                    currency=str(a.get("currency") or "EUR"), mask=iban[-4:] if iban else "",
                                    kind="savings" if "SVGS" in str(a.get("cash_account_type") or "").upper() else "bank"))
            h = str(a.get("identification_hash") or "")
            if h:
                hashes[uid] = h
        return accs, hashes

    async def adopt_session(self, session_id: str, person: str) -> Tuple[Connection, List[FeedAccount], Dict[str, str]]:
        """SPEC §932: `GET /sessions/{id}` for a session made earlier by THIS application (same app id and key), no new consent.
        A 401/403 means another application owns it: `different_application` (a new consent would be unavoidable, and is NOT
        started here). A session that is not AUTHORIZED any more is `ConsentExpired`."""
        sid = (session_id or "").strip()
        if not sid or len(sid) > 200 or any(c.isspace() or c in "/?#" for c in sid):
            raise AdoptionError("session_not_found", "that is not a session id")
        try:
            d = await self._call("GET", "/sessions/" + quote(sid, safe=""), endpoint="session")
        except BudgetExceeded:
            raise
        except RateLimited as e:
            raise AdoptionError("rate_limited", "the provider rate limit was reached: try again later") from e
        except ProviderError as e:
            st = getattr(e, "status", None)
            if st in (401, 403):
                raise AdoptionError("different_application",
                                    "this session belongs to another application: a new consent is needed (not started)") from e
            if st in (400, 404, 422):
                raise AdoptionError("session_not_found", "the provider does not know this session") from e
            if st is None:
                raise AdoptionError("unreachable", str(e)) from e
            raise
        status = str(d.get("status") or "AUTHORIZED").upper()
        if status in ("EXPIRED", "REVOKED", "CLOSED"):
            raise ConsentExpired("the session is over: link the bank again")
        if status != "AUTHORIZED":
            raise AdoptionError("session_not_authorized", f"the session is {status.lower()}: it cannot be adopted")
        items = d.get("accounts_data") or d.get("accounts") or []
        accs, hashes = self._accounts(items if isinstance(items, list) else [])
        if not accs:
            raise AdoptionError("bad_response", "the session lists no account")
        asp = d.get("aspsp") or {}
        conn = Connection(id=sid, provider=self.id, institution_id=f"{asp.get('country', '')}:{asp.get('name', '')}",
                          institution_name=str(asp.get("name") or ""), person=person,
                          consent_expires_at=_parse_dt((d.get("access") or {}).get("valid_until")))
        return conn, accs, hashes

    async def revoke_session(self, session_id: str) -> bool:
        """`DELETE /sessions/{id}`: ends the session at the provider, for every consumer of it. 404 = already gone (False).
        The application's key signs the request and appears in no message and no log."""
        sid = (session_id or "").strip()
        if not sid or len(sid) > 200 or any(c.isspace() or c in "/?#" for c in sid):
            raise RevokeError("session_not_found", "that is not a session id")
        try:
            await self._call("DELETE", "/sessions/" + quote(sid, safe=""), endpoint="revoke")
        except BudgetExceeded:
            raise
        except RateLimited as e:
            raise RevokeError("rate_limited", "the provider rate limit was reached: try again later") from e
        except ProviderError as e:
            st = getattr(e, "status", None)
            if st in (400, 404, 422):
                return False
            if st in (401, 403):
                raise RevokeError("not_permitted", "the provider refused: the session belongs to another application") from e
            if st is None:
                raise RevokeError("unreachable", "the provider could not be reached") from e
            raise RevokeError("provider_error", f"the provider answered {int(st)}") from e
        return True

    async def balances(self, connection: Connection, account_uid: str) -> List[FeedBalance]:
        d = await self._call("GET", f"/accounts/{account_uid}/balances", endpoint="balances")
        rows = d.get("balances") or []
        prefer = {"CLBD": 0, "ITBD": 1, "XPCD": 2, "ITAV": 3, "CLAV": 4}
        rows = sorted(rows, key=lambda b: prefer.get(str(b.get("balance_type") or ""), 9))
        out = []
        for b in rows:
            amt = b.get("balance_amount") or {}
            try:
                v = float(amt.get("amount"))
            except (TypeError, ValueError):
                continue
            out.append(FeedBalance(account_uid=account_uid, amount=v, currency=str(amt.get("currency") or "EUR"),
                                   as_of=_parse_day(b.get("reference_date"))))
        return out

    async def transactions(self, connection: Connection, account_uid: str, since: date,
                           until: date, progress: Optional[Dict[str, Any]] = None) -> List[FeedTransaction]:
        prog = progress if progress is not None else {}
        out: List[FeedTransaction] = prog.setdefault("rows", [])
        key = str(prog.get("key") or "")
        for _ in range(MAX_PAGES):
            params = {"date_from": since.isoformat(), "date_to": until.isoformat(), "transaction_status": "BOOK"}
            if key:
                params["continuation_key"] = key
            d = await self._call("GET", f"/accounts/{account_uid}/transactions", params=params, endpoint="transactions")
            for t in d.get("transactions") or []:
                x = self._tx(account_uid, t)
                if x is not None:
                    out.append(x)
            key = str(d.get("continuation_key") or "")
            prog["key"] = key                         # the page is in: a stop from here on resumes AFTER it
            if not key:
                break
        return out

    async def raw_transactions(self, connection: Connection, account_uid: str, since: date,
                               until: date, progress: Optional[Dict[str, Any]] = None) -> Optional[List[RawFeedRow]]:
        """Booked movements, then pending ones (a bank that cannot list pending ones does not stop the booked pass).
        Sign: `credit_debit_indicator` DBIT is negative, CRDT positive; the payload is the object as the bank sent it."""
        prog = progress if progress is not None else {}
        out: List[RawFeedRow] = prog.setdefault("rows", [])
        for status, label in (("BOOK", "booked"), ("PDNG", "pending")):
            key = str(prog.get("key") or "") if status == "BOOK" else ""
            try:
                for _ in range(MAX_PAGES):
                    params = {"date_from": since.isoformat(), "date_to": until.isoformat(), "transaction_status": status}
                    if key:
                        params["continuation_key"] = key
                    d = await self._call("GET", f"/accounts/{account_uid}/transactions", params=params,
                                         endpoint="transactions" if status == "BOOK" else "pending")
                    for t in d.get("transactions") or []:
                        # a bank that ignores `transaction_status` returns the same list twice: each pass keeps only what its own
                        # entries say they are (an entry without a status is what the pass asked for)
                        x = self._tx(account_uid, t, accept=(status,), default=status)
                        if x is not None:
                            out.append(RawFeedRow(x, t, label))
                    key = str(d.get("continuation_key") or "")
                    if status == "BOOK":
                        prog["key"] = key
                    if not key:
                        break
            except (ConsentExpired, RateLimited):
                raise
            except ProviderError:                 # includes BudgetExceeded: the pending pass is optional
                if status == "BOOK":
                    raise
        return out

    async def account_number(self, connection: Connection, account_uid: str) -> str:
        try:
            d = await self._call("GET", f"/accounts/{account_uid}/details", endpoint="details")
        except (ConsentExpired, RateLimited):
            raise
        except ProviderError:
            return ""
        ident = d.get("account_id") or {}
        return str(ident.get("iban") or ident.get("other") or "")

    @staticmethod
    def _tx(account_uid: str, t: Dict[str, Any], accept: Tuple[str, ...] = ("BOOK",),
            default: str = "BOOK") -> Optional[FeedTransaction]:
        if str(t.get("status") or default).upper() not in accept:
            return None
        amt = t.get("transaction_amount") or {}
        try:
            v = abs(float(amt.get("amount")))
        except (TypeError, ValueError):
            return None
        debit = str(t.get("credit_debit_indicator") or "").upper() == "DBIT"
        day = _parse_day(t.get("booking_date")) or _parse_day(t.get("value_date")) or _parse_day(t.get("transaction_date"))
        if day is None:
            return None
        party = (t.get("creditor") if debit else t.get("debtor")) or {}
        rem = t.get("remittance_information") or []
        desc = " ".join(str(x) for x in rem) if isinstance(rem, list) else str(rem)
        return FeedTransaction(account_uid=account_uid, booked_at=day, amount=-v if debit else v,
                               currency=str(amt.get("currency") or "EUR"), counterparty=str(party.get("name") or ""),
                               description=(desc or str(t.get("note") or "")).strip()[:300],
                               uid=str(t.get("entry_reference") or t.get("transaction_id") or ""))


def _factory(env: Dict[str, str]) -> EnableBankingProvider:
    key_path = (env.get("FINANCE_EB_KEY_FILE") or "").strip()
    pem = ""
    if key_path:
        try:
            with open(key_path, encoding="utf-8") as fh:
                pem = fh.read()
        except OSError:
            pem = ""
    return EnableBankingProvider(secret(env, "FINANCE_EB_APP_ID"), pem, (env.get("FINANCE_EB_BASE_URL") or BASE_URL))


register("enable_banking", _factory)
