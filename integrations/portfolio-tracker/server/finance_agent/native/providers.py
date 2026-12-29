# SPDX-License-Identifier: MPL-2.0
"""The neutral open-banking interface (SPEC §904).

Every installer picks THEIR provider; ERI never assumes one. A provider turns
an open-banking service into these few calls, and nothing else leaks out: the
store, the sync job and the screens only ever see `model.py` records.

Credentials live in files on the host (`*_FILE` environment variables), never in the repository,
never in a log, never in a response.
"""
from __future__ import annotations

import abc
import os
import re
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any, Callable, Dict, List, Optional, Tuple

from .model import Connection, ConsentStart, FeedAccount, FeedBalance, FeedTransaction, Institution


class ProviderError(Exception):
    """The provider failed (network, refused, bad answer). The message never carries a secret."""
    status = None            # the HTTP status when the failure was an answer (set by the adapter), else None
    code = "provider_error"  # a stable class; subclasses and `error_code` refine it. Never the provider's own words
    endpoint = None          # the call that failed (`transactions`, `balances`...), set by the adapter: our own word, never a URL
    detail = None            # the provider's enum-like error code (`^[A-Z][A-Z0-9_]{2,48}$`), never its free text


_DETAIL = re.compile(r"^[A-Z][A-Z0-9_]{2,48}$")


def error_code(e: BaseException) -> str:
    """The CODE of a provider failure, for what is stored (connection, account health), shown or put in a model's context:
    a stable class, plus the HTTP status when the failure was an answer (`provider_error:502`). The provider's own free text is
    never kept: it may echo identifiers, and the screens promise «never the bank's own text»."""
    if isinstance(e, ConsentExpired):
        return "consent_expired"
    if isinstance(e, RateLimited):
        return "rate_limited"
    if isinstance(e, NotConfigured):
        return "provider_unconfigured"
    code = str(getattr(e, "code", "") or "provider_error")
    if code == "provider_error" and getattr(e, "status", None):
        out = f"provider_error:{int(e.status)}"
        ep = str(getattr(e, "endpoint", "") or "")
        if ep.isalnum():
            out += f":{ep}"
            dt = str(getattr(e, "detail", "") or "")
            if _DETAIL.match(dt):
                out += f":{dt}"
        return out
    return code if code.replace("_", "").isalnum() else "provider_error"


class ConsentExpired(ProviderError):
    """The person's consent is over: the connection needs to be linked again."""


class NotConfigured(ProviderError):
    code = "provider_unconfigured"


class RateLimited(ProviderError):
    """The bank (or the provider) answered 429. `retry_after` is the seconds it asked for, when it said. The call guard
    turns this into a persisted block of the whole connection (SPEC §932)."""

    def __init__(self, message: str = "the bank rate limit was reached: try again later", retry_after: Optional[int] = None):
        super().__init__(message)
        self.retry_after = retry_after


class BudgetExceeded(ProviderError):
    """The call guard refused a call BEFORE it was made (SPEC §932). `code` is stable: `daily_budget`, `endpoint_not_allowed`,
    `blocked`, `min_interval`, `external_consumer`, `ledger_unavailable`. Not a bank failure: the sync defers, it does not mark an error."""

    def __init__(self, code: str, message: str = "", blocked_until: Optional[datetime] = None):
        super().__init__(message or f"call refused by the budget guard ({code})")
        self.code = code
        self.blocked_until = blocked_until


class AdoptionError(ProviderError):
    """An existing provider session could not be adopted (SPEC §932). `code` is stable: `different_application`,
    `session_not_found`, `adoption_unsupported`, `already_linked`, `rate_limited`, `unreachable`, `bad_response`,
    `new_consent_blocked`. No new consent is ever started as a fallback."""

    def __init__(self, code: str, message: str = ""):
        super().__init__(message or f"session adoption failed ({code})")
        self.code = code


class RevokeError(ProviderError):
    """A bank session could not be revoked. `code` is stable: `revoke_unsupported` (the provider has no such call),
    `not_permitted` (the session belongs to another application), `unreachable`, `rate_limited`. A session the provider no longer
    knows is NOT an error: revoking is idempotent (`revoke_session` returns False)."""

    def __init__(self, code: str, message: str = ""):
        super().__init__(message or f"session revocation failed ({code})")
        self.code = code


ENDPOINTS = ("transactions", "balances", "details", "pending")      # what an unattended run may ask a bank for
BOOKED_ONLY = ("transactions",)
DEFAULT_MAX_CALLS = 4          # background fetches per day that many banks allow (PSD2); every request counts, pages too


@dataclass
class ConnectionPolicy:
    """What ERI may ask ONE bank connection per day (SPEC §932). Stored per connection; the defaults are the conservative ones.

    A call counts when it is a request to the bank's data endpoints, pagination included. The allowance per account and day is
    `allowance()`: `max_calls_per_day` minus what an external consumer of the same session keeps for itself."""
    max_calls_per_day: int = DEFAULT_MAX_CALLS     # per account, all endpoints
    endpoints: Tuple[str, ...] = ENDPOINTS         # allow-list: transactions | balances | details | pending
    first_days: int = 90                           # window of the first run (also the cap of one run)
    page_days: int = 0                             # days of movements one page of this bank holds, once measured: the first fetch is planned at that many pages. 0 = unknown (one page is planned; a stop mid-way resumes anyway)
    boundary_date: Optional[date] = None           # never read movements before this day (the history import owns what is older)
    min_interval_minutes: int = 0                  # minimum gap between two calls to the same connection
    runs_per_day: int = 1                          # complete sync runs per account and day (a second run the same day is a no-op)
    block_hours: int = 6                           # persisted block after a 429
    external_consumer: bool = False                # another workflow fetches the same session (pilot, parallel run)
    external_reserved_per_day: int = 0             # calls per account/day kept for that consumer
    one_fetch_per_day: bool = False                # bank-specific policy: 1 call, booked transactions, nothing else
    n8n_reference: str = ""                        # documentation only: the measured calls/day of the external workflow (not enforced)

    def __post_init__(self) -> None:
        self.endpoints = tuple(e for e in ENDPOINTS if e in set(self.endpoints))
        self.max_calls_per_day = max(0, int(self.max_calls_per_day))
        self.external_reserved_per_day = max(0, int(self.external_reserved_per_day))
        self.runs_per_day = max(0, int(self.runs_per_day))
        self.page_days = max(0, int(self.page_days))
        if self.one_fetch_per_day:                 # the restrictive-bank policy cannot be widened by another field
            self.max_calls_per_day = min(self.max_calls_per_day or 1, 1)
            self.endpoints = tuple(e for e in self.endpoints if e in BOOKED_ONLY) or BOOKED_ONLY

    @classmethod
    def restricted(cls, **kw: Any) -> "ConnectionPolicy":
        """A bank that allows ONE fetch per account and day: booked transactions only, no balance, no details, no pending."""
        kw.update(one_fetch_per_day=True, max_calls_per_day=1, endpoints=BOOKED_ONLY)
        return cls(**kw)

    def allowance(self) -> int:
        """Calls ERI may make per account and day. 0 while an external consumer is configured on a one-fetch bank."""
        if self.one_fetch_per_day and self.external_consumer:
            return 0
        return max(0, self.max_calls_per_day - self.external_reserved_per_day)

    def allows(self, endpoint: str) -> bool:
        return endpoint in self.endpoints

    def to_dict(self) -> Dict[str, Any]:
        return {"max_calls_per_day": self.max_calls_per_day, "endpoints": list(self.endpoints), "first_days": self.first_days, "page_days": self.page_days,
                "boundary_date": self.boundary_date.isoformat() if self.boundary_date else None,
                "min_interval_minutes": self.min_interval_minutes, "runs_per_day": self.runs_per_day,
                "block_hours": self.block_hours, "external_consumer": self.external_consumer,
                "external_reserved_per_day": self.external_reserved_per_day, "one_fetch_per_day": self.one_fetch_per_day,
                "n8n_reference": self.n8n_reference}

    @classmethod
    def from_dict(cls, d: Optional[Dict[str, Any]]) -> "ConnectionPolicy":
        d = dict(d or {})
        b = d.get("boundary_date")
        known = {k: d[k] for k in ("max_calls_per_day", "first_days", "page_days", "min_interval_minutes", "runs_per_day", "block_hours",
                                   "external_consumer", "external_reserved_per_day", "one_fetch_per_day", "n8n_reference") if k in d}
        if "endpoints" in d:
            known["endpoints"] = tuple(d["endpoints"] or ())
        known["boundary_date"] = date.fromisoformat(b) if isinstance(b, str) and b else None
        return cls(**known)


@dataclass
class RawFeedRow:
    """One transaction as the raw ledger wants it (SPEC §925): the neutral row, the bank's ORIGINAL object, and the status."""
    tx: FeedTransaction
    payload: Dict[str, Any]
    status: str = "booked"           # booked | pending
    pending_link: str = ""           # on a booked row: the provider's id of the pending movement it settles, when exposed


class BankFeedProvider(abc.ABC):
    id = "provider"
    # what the provider promises about `FeedTransaction.uid`: `stable` (the same movement keeps its id for ever), `session`
    # (it may change when the person re-links or the bank reissues it) or `none` (no id). The raw ledger trusts the id
    # tier only for `stable`; otherwise the fingerprint tiers decide (SPEC §925.2).
    id_stability = "session"
    raw_version = ""                 # non-empty = this adapter returns the original object through `raw_transactions`
    # what this provider can do; the screen offers only what is true
    caps: Dict[str, bool] = {"institutions": True, "consent": True, "transactions": True, "balances": True,
                             "logos": False}
    # SPEC §932: the call guard (`budget.CallGate`) set by `BudgetedProvider`. An adapter that makes several HTTP requests per
    # method (pages, pending pass) calls `await self.gate_call(endpoint)` before EACH request and sets `paged_gate = True`;
    # otherwise the wrapper books one call per method.
    gate = None
    paged_gate = False
    # An adapter that pages its transaction list and can pick a fetch up where it stopped sets `supports_resume` and accepts a `progress` dict on
    # `transactions` / `raw_transactions`: `{"key": the bank's continuation key to start from, "rows": what arrived so far}`, updated after every page
    # (`key` is "" once the last page is in). A guarded run that runs out of calls mid-way keeps the key (`budget.BudgetedProvider`) and resumes next time.
    supports_resume = False

    async def gate_call(self, endpoint: str) -> None:
        if self.gate is not None:
            await self.gate.before(endpoint)

    async def gate_done(self, endpoint: str, status: int) -> None:
        if self.gate is not None:
            await self.gate.after(endpoint, status)

    async def adopt_session(self, session_id: str, person: str) -> Tuple[Connection, List[FeedAccount], Dict[str, str]]:
        """Register a session that already exists at the provider (made by the same application) WITHOUT a new consent.
        Returns the connection, its accounts and {account uid: identification hash} (may be empty). Raises `AdoptionError`."""
        raise AdoptionError("adoption_unsupported", f"the provider {self.id} cannot adopt an existing session")

    async def revoke_session(self, session_id: str) -> bool:
        """End a session at the provider (the person's consent for ERI AND for any other consumer of the same session).
        True = revoked now, False = the provider no longer knew it. Raises `RevokeError`. One request: an adapter that
        pages its requests asks `gate_call("revoke")` before it."""
        raise RevokeError("revoke_unsupported", f"the provider {self.id} cannot revoke a session")

    @abc.abstractmethod
    async def institutions(self, country: str) -> List[Institution]: ...

    @abc.abstractmethod
    async def start_consent(self, institution_id: str, country: str, redirect_url: str, state: str,
                            valid_days: int) -> ConsentStart: ...

    @abc.abstractmethod
    async def complete_consent(self, code: str, person: str) -> Tuple[Connection, List[FeedAccount]]: ...

    @abc.abstractmethod
    async def balances(self, connection: Connection, account_uid: str) -> List[FeedBalance]: ...

    @abc.abstractmethod
    async def transactions(self, connection: Connection, account_uid: str, since: date,
                           until: date) -> List[FeedTransaction]: ...

    async def raw_transactions(self, connection: Connection, account_uid: str, since: date,
                               until: date) -> Optional[List[RawFeedRow]]:
        """The same movements as `transactions`, plus the original objects and the pending ones. None = this adapter does
        not return the original object, so the raw ledger does not accept it (a new adapter must implement this)."""
        return None

    async def account_number(self, connection: Connection, account_uid: str) -> str:
        """The FULL number of the account when the bank exposes it (for the stable `account_ref`), else ''. Never stored."""
        return ""

    async def aclose(self) -> None:
        return None


_REGISTRY: Dict[str, Callable[[Dict[str, str]], BankFeedProvider]] = {}


def register(provider_id: str, factory: Callable[[Dict[str, str]], BankFeedProvider]) -> None:
    _REGISTRY[provider_id] = factory


def available() -> List[str]:
    _load_builtin()
    return sorted(_REGISTRY)


def build(provider_id: str, env: Optional[Dict[str, str]] = None) -> BankFeedProvider:
    _load_builtin()
    env = os.environ if env is None else env
    f = _REGISTRY.get((provider_id or "").strip().lower())
    if f is None:
        raise NotConfigured(f"unknown bank feed provider {provider_id!r}; available: {', '.join(sorted(_REGISTRY)) or 'none'}")
    return f(dict(env))


def _load_builtin() -> None:
    if "enable_banking" not in _REGISTRY:
        from . import enable_banking  # noqa: F401  (registers itself)
    if "powens" not in _REGISTRY:
        from . import powens  # noqa: F401  (registers itself)


def secret(env: Dict[str, str], name: str) -> str:
    """`NAME` or the content of the file named by `NAME_FILE` (one line). Empty when neither is set."""
    path = (env.get(name + "_FILE") or "").strip()
    if path:
        try:
            with open(path, encoding="utf-8") as fh:
                return fh.read().strip()
        except OSError:
            return ""
    return (env.get(name) or "").strip()
