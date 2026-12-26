# SPDX-License-Identifier: MPL-2.0
"""ERI Finance: the setup checklist and the per-person data source (SPEC §937). Hidden from the OpenAPI document: no agent tool.

* `GET /native/setup` answers the configuring agent: what is set up and what is missing, as booleans, counts and env variable NAMES.
  Never a value, a path, a key, an identifier of a bank or an amount. `detail=1` (asked by brain-assist for an administrator only)
  adds the host-level checklist; without it the answer is one summary of the caller's own side. `probe=1` makes ONE call to the
  provider's list of banks (the only call a checklist can cause, cached 10 minutes per provider); the default makes none.
* `GET /native/source` says which source answers the caller and whether each switch is possible, with counts only.
* `POST /native/source` flips the caller's source after the person approved the card (brain-assist, SPEC §937). Nothing is copied,
  moved or deleted: the source left is untouched and the same call switches back.
"""
from __future__ import annotations

import logging
import os
import stat
import time
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, ConfigDict

from ..identity import Caller
from ..native import budget, boundary, legacy_feed, person_setting, providers, wiring as native
from ..native.providers import ProviderError, error_code
from ..native.store import StoreError
from . import routes as R

router = APIRouter(prefix="/app/view/v1/native", include_in_schema=False)
log = logging.getLogger("finance-agent.view.setup")
PROBE_TTL_S = 600.0
_PROBES: Dict[str, Tuple[float, Dict[str, Any]]] = {}

# What each provider needs on the host: (variable, kind). `secret` = the value or `<NAME>_FILE`; `file` = a path to a file the
# operator creates (key, vault); `plain` = a non-secret setting. Only the NAMES ever leave this module.
REQUIRES: Dict[str, Tuple[Tuple[str, str], ...]] = {
    "enable_banking": (("FINANCE_EB_APP_ID", "secret"), ("FINANCE_EB_KEY_FILE", "file")),
    "powens": (("FINANCE_POWENS_DOMAIN", "plain"), ("FINANCE_POWENS_CLIENT_ID", "secret"),
               ("FINANCE_POWENS_CLIENT_SECRET", "secret"), ("FINANCE_POWENS_TOKEN_FILE", "file")),
}


async def _caller(request: Request) -> Caller:
    return R._A().identity.identify(request)


def _store(request: Request):
    st = native.get_store(request)
    if st is None:
        raise HTTPException(409, "finance.source_unavailable: the native mode is not enabled on this server (FINANCE_NATIVE_ENABLED)")
    return st


def _check_item(name: str, kind: str) -> str:
    """ok | missing | unreadable | loose_mode. Looks at the file's existence and mode (never its content)."""
    env = os.environ
    if kind == "plain":
        return "ok" if (env.get(name) or "").strip() else "missing"
    if kind == "secret":
        path = (env.get(name + "_FILE") or "").strip()
        if not path:
            return "ok" if (env.get(name) or "").strip() else "missing"
        return _file_state(path, must_exist=True)
    path = (env.get(name) or "").strip()
    return _file_state(path, must_exist=True) if path else "missing"


def _file_state(path: str, must_exist: bool) -> str:
    try:
        st = os.stat(path)
    except FileNotFoundError:
        return "missing" if must_exist else "ok"
    except OSError:
        return "unreadable"
    if not stat.S_ISREG(st.st_mode) or not os.access(path, os.R_OK):
        return "unreadable"
    return "loose_mode" if st.st_mode & 0o077 else "ok"


def _provider_rows(request: Request, detail: bool) -> List[Dict[str, Any]]:
    from .writes import _configured, _default_id
    on = set(_configured(request))
    dflt = _default_id(request)
    rows = []
    for pid in sorted(on | set(providers.available())):
        row: Dict[str, Any] = {"id": pid, "configured": pid in on, "default": pid == dflt}
        if detail:
            row["checks"] = [{"name": n, "state": _check_item(n, k)} for n, k in REQUIRES.get(pid, ())]
        rows.append(row)
    return rows


async def _connections(request: Request, person: str) -> List[Dict[str, Any]]:
    st = _store(request)
    now = datetime.now(timezone.utc)
    ledger = getattr(request.app.state, "call_ledger", None) or budget.PgLedger(_dsn())
    accs = await st.accounts(person)
    out = []
    for c in await st.connections(person):
        row: Dict[str, Any] = {"provider": c.provider, "state": c.state, "accounts": sum(1 for a in accs if a.connection_id == c.id),
                               "consent_ends": c.consent_expires_at.date().isoformat() if c.consent_expires_at else None,
                               "consent_days_left": (c.consent_expires_at - now).days if c.consent_expires_at else None}
        try:
            pol = await ledger.policy(c.id)
            until = await ledger.blocked_until(c.id, now)
            row["budget"] = {"allowance_per_account_day": pol.allowance(), "max_calls_per_day": pol.max_calls_per_day,
                             "one_fetch_per_day": pol.one_fetch_per_day, "external_consumer": pol.external_consumer,
                             "external_reserved_per_day": pol.external_reserved_per_day, "runs_per_day": pol.runs_per_day,
                             "endpoints": list(pol.endpoints), "blocked_until": until.isoformat() if until else None}
        except (StoreError, ProviderError):
            row["budget"] = None                       # the call ledger is not reachable: say so, invent nothing
        out.append(row)
    return out


def _dsn() -> str:
    from ..native.store import dsn_from_env
    return dsn_from_env()


async def _feed(request: Request, person: str) -> Dict[str, Any]:
    from ..native.feedstore import alias_source_from_env, feed_store_from_env
    out: Dict[str, Any] = {"enabled": legacy_feed.enabled(), "wealthfolio_push": legacy_feed.push_enabled(), "opted_in": None,
                           "aliased_accounts": None}
    if not out["enabled"]:
        return out
    try:
        fs = getattr(request.app.state, "feed_store", None) or feed_store_from_env()
        out["opted_in"] = await fs.has_optin(person)
        als = getattr(request.app.state, "alias_source", None) or alias_source_from_env()
        out["aliased_accounts"] = len(await als.aliases())
    except StoreError:
        pass
    return out


def _boundary() -> Dict[str, Any]:
    path = boundary._path()
    return {"file_configured": bool(path), "recorded_accounts": len(boundary._load(path)) if path else 0}


async def _probe(request: Request, provider: Optional[str], country: str) -> Dict[str, Any]:
    """ONE call to the provider's list of banks (the lightest call it has), cached for PROBE_TTL_S per provider."""
    from .writes import _provider
    key = (provider or "default") + ":" + country.upper()
    hit = _PROBES.get(key)
    if hit and hit[0] > time.monotonic():
        return {**hit[1], "cached": True}
    try:
        p = _provider(request, provider)
    except HTTPException as e:
        return {"reachable": False, "reason": "not_configured", "detail": str(e.detail)[:120]}
    try:
        n = len(await p.institutions(country.upper()))
        res = {"reachable": True, "banks": n}
    except ProviderError as e:
        res = {"reachable": False, "reason": "provider_error", "detail": error_code(e)}
    finally:
        await p.aclose()
    _PROBES[key] = (time.monotonic() + PROBE_TTL_S, res)
    return {**res, "cached": False}


@router.get("/setup", dependencies=[Depends(R._on)])
async def setup(request: Request, who: Caller = Depends(_caller), detail: int = Query(0, ge=0, le=1), probe: int = Query(0, ge=0, le=1),
                provider: Optional[str] = Query(None, max_length=40), country: str = Query("FR", min_length=2, max_length=2)):
    """The setup checklist (see the module docstring). Counts, booleans and env names only."""
    st = _store(request)
    person = who.user.lower()
    try:
        accounts = await st.accounts(person)
        reachable = True
    except StoreError:
        accounts, reachable = [], False
    out: Dict[str, Any] = {
        "native_enabled": True, "store_reachable": reachable,
        "source": {"current": native.mode_for(person, who.wealthfolio() is not None), "wrapper_linked": who.wealthfolio() is not None},
        "accounts": {"total": len(accounts), "linked": sum(1 for a in accounts if a.connection_id),
                     "manual": sum(1 for a in accounts if a.manual)},
        "providers": _provider_rows(request, bool(detail)),
        "link": {"redirect_url_set": bool((os.environ.get("FINANCE_LINK_REDIRECT_URL") or "").strip())},
    }
    if reachable:
        out["connections"] = await _connections(request, person)
        out["feed"] = await _feed(request, person)
    if detail:
        out["boundary"] = _boundary()
        out["raw_ledger"] = {"enabled": (os.environ.get("FINANCE_RAW_ENABLED") or "").strip().lower() in ("1", "true", "yes", "on"),
                             "key_file": _check_item("FINANCE_RAW_KEY_FILE", "file")}
        out["database"] = {"dsn_configured": bool(_dsn())}
    if probe:
        out["probe"] = await _probe(request, provider, country)
    return out


def _wrapper_ready(who: Caller) -> Tuple[bool, str]:
    return (True, "") if who.wealthfolio() is not None else (False, "no portfolio app is linked for you: link it in Settings → Connected modules")


async def _native_ready(request: Request, person: str) -> Tuple[bool, str]:
    try:
        n = len(await _store(request).accounts(person))
    except StoreError:
        return False, "the native store is not reachable"
    return (True, "") if n else (False, "no native account yet: link a bank, adopt a session or add an account first")


async def _view(request: Request, who: Caller) -> Dict[str, Any]:
    person = who.user.lower()
    st = person_setting.stored(person)
    cur = native.mode_for(person, who.wealthfolio() is not None)
    nat, wrap = await _native_ready(request, person), _wrapper_ready(who)
    return {"current": cur, "stored": bool(st), "previous": (st or {}).get("previous_source"), "state": (st or {}).get("state", "bootstrap"),
            "wrapper_linked": who.wealthfolio() is not None,
            "can_switch": {"native": {"ok": nat[0], "reason": nat[1]}, "wrapper": {"ok": wrap[0], "reason": wrap[1]}}}


@router.get("/source", dependencies=[Depends(R._on)])
async def source_get(request: Request, who: Caller = Depends(_caller)):
    _store(request)
    return await _view(request, who)


class _Source(BaseModel):
    model_config = ConfigDict(extra="forbid")
    source: str


@router.post("/source", dependencies=[Depends(R._on)])
async def source_set(body: _Source, request: Request, who: Caller = Depends(_caller)):
    """Flip the CALLER'S source. Called by brain-assist after the person approved the card; an idempotent, reversible flip."""
    _store(request)
    person = who.user.lower()
    if body.source not in person_setting.SOURCES:
        raise HTTPException(422, "source: wrapper | native")
    ss = native.setting_store(request)
    cur = native.mode_for(person, who.wealthfolio() is not None)
    ready = await _native_ready(request, person) if body.source == "native" else _wrapper_ready(who)
    try:
        await ss.ensure_schema()
    except StoreError:
        raise HTTPException(503, "the native store is not available")
    try:
        res = await person_setting.switch(ss, person, body.source, cur, ready=ready, note="approved on the phone")
    except person_setting.SwitchRefused as e:
        if e.code == "invalid":
            raise HTTPException(422, e.message)
        raise HTTPException(409 if e.code == "not_ready" else 502,
                            ("finance.switch_not_ready: " if e.code == "not_ready" else "finance.switch_failed: ") + e.message)
    log.info("finance source switched (changed=%s)", res.get("changed"))
    return {**res, **await _view(request, who)}
