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
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any, Callable, Dict, List, Optional, Tuple

from .model import Connection, ConsentStart, FeedAccount, FeedBalance, FeedTransaction, Institution


class ProviderError(Exception):
    """The provider failed (network, refused, bad answer). The message never carries a secret."""


class ConsentExpired(ProviderError):
    """The person's consent is over: the connection needs to be linked again."""


class NotConfigured(ProviderError):
    pass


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
