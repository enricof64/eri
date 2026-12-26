# SPDX-License-Identifier: MPL-2.0
"""One door to the cash-flow facts about the past (`pay_period`, `account_roles`, `own_pairs`): the Rust `eri-finance-match` over localhost when
`FINANCE_MATCH_URL` is set and answers, else the Python reference (`cashflow_period`), saying which one answered. The two are held to the
same cases by `shared/finance-match-golden`, so the answer is the same either way. Nothing leaves this host: a non-local URL is ignored."""
from __future__ import annotations

import logging
import os
from datetime import date
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple
from urllib.parse import urlparse

from . import cashflow_annual as CA, cashflow_expected as CE, cashflow_period as CP, cashflow_reserve as CR, subscriptions as S
from .types import PlanAccount, PlanTx

log = logging.getLogger("finance-agent.plan.cashflow")


def _url(env: Optional[Mapping[str, str]] = None) -> str:
    e = os.environ if env is None else env
    url = (e.get("FINANCE_MATCH_URL") or "").strip()
    host = (urlparse(url).hostname or "").lower()
    if not url or (host not in ("127.0.0.1", "localhost", "::1") and not host.endswith(".internal") and "." in host):
        return ""
    return url.rstrip("/")


def _txs(txs: Sequence[PlanTx]) -> List[Dict[str, Any]]:
    return [{"id": t.id, "date": t.day.isoformat(), "cents": t.cents, "account": t.account, "desc": t.desc, "merchant": t.merchant,
             "tipo": t.tipo, "pending": t.pending, "currency": t.currency, "manual_spend": t.manual_spend} for t in txs]


def _accts(accounts: Sequence[PlanAccount]) -> List[Dict[str, Any]]:
    return [{"id": a.id, "name": a.name, "kind": a.kind, "is_card": a.is_card, "holders": list(a.holders), "currency": a.currency} for a in accounts]


async def _post(url: str, body: Dict[str, Any], transport: Any) -> Optional[Dict[str, Any]]:
    import httpx
    try:
        async with httpx.AsyncClient(timeout=10.0, transport=transport) as c:
            r = await c.post(url + "/v1/match", json={"v": 1, **body})
        doc = r.json()
        if r.status_code == 200 and doc.get("v") == 1 and isinstance(doc.get("result"), dict):
            return doc["result"]
    except Exception as e:  # noqa: BLE001 - never echo the URL or the body
        log.warning("match engine unavailable (%s): the Python reference answers", type(e).__name__)
        return None
    log.warning("match engine refused the request: the Python reference answers")
    return None


async def pay_period(txs: Sequence[PlanTx], accounts: Sequence[PlanAccount], today: date, *, holidays: Iterable[date] = (), mode: str = "auto",
                     day: Optional[int] = None, primary: str = "", income: Iterable[str] = (), env: Optional[Mapping[str, str]] = None,
                     transport: Any = None) -> Dict[str, Any]:
    hol, inc = sorted(holidays), sorted(income)
    url = _url(env)
    if url:
        got = await _post(url, {"op": "pay_period", "today": today.isoformat(), "txs": _txs(txs), "accounts": _accts(accounts),
                                "params": {"holidays": [h.isoformat() for h in hol], "mode": mode, "day": day, "primary": primary, "income_accounts": inc}},
                          transport)
        if got is not None:
            return {**got, "engine": "rust"}
    return {**CP.pay_period(txs, accounts, today, holidays=hol, mode=mode, day=day, primary=primary, income=inc), "engine": "python"}


async def account_roles(txs: Sequence[PlanTx], accounts: Sequence[PlanAccount], streams: Sequence[Mapping[str, Any]], today: date, *,
                        flagged: Iterable[str] = (), env: Optional[Mapping[str, str]] = None, transport: Any = None) -> Dict[str, Any]:
    flag = sorted(flagged)
    url = _url(env)
    if url:
        got = await _post(url, {"op": "account_roles", "today": today.isoformat(), "txs": _txs(txs), "accounts": _accts(accounts),
                                "streams": [dict(s) for s in streams], "params": {"side_activity": flag}}, transport)
        if got is not None:
            return {**got, "engine": "rust"}
    return {"suggestions": CP.account_roles(accounts, txs, streams, today, flagged=flag), "engine": "python"}


async def own_pairs(txs: Sequence[PlanTx], accounts: Sequence[PlanAccount], today: date, *, window_days: int = CP.PAIR_WINDOW_DAYS, own: Iterable[str] = (),
                    linked: Iterable[str] = (), rejected: Iterable[Tuple[str, str]] = (), roles: Optional[Mapping[str, Sequence[str]]] = None,
                    env: Optional[Mapping[str, str]] = None, transport: Any = None) -> Dict[str, Any]:
    """Transfers between the person's own accounts (24.1): `{pairs[], queue[], neutral[], window_days, engine}`. Proposals only. A bad window is a ValueError."""
    own_l, link, rej = sorted(own), sorted(set(linked)), sorted({tuple(x) for x in rejected})
    rl = {k: list(v) for k, v in sorted((roles or {}).items())}
    CP.own_pairs([], [], today, window_days=window_days)            # validates the window the same way on both engines
    url = _url(env)
    if url:
        got = await _post(url, {"op": "own_pairs", "today": today.isoformat(), "txs": _txs(txs), "accounts": _accts(accounts),
                                "params": {"window_days": window_days, "own_accounts": own_l, "linked": link, "rejected": [list(x) for x in rej], "roles": rl}}, transport)
        if got is not None:
            return {**got, "engine": "rust"}
    return {**CP.own_pairs(txs, accounts, today, window_days=window_days, own=own_l, linked=link, rejected=rej, roles=rl), "engine": "python"}


async def expected_match(occurrences: Sequence[Mapping[str, Any]], txs: Sequence[PlanTx], today: date, *, auto: bool = False, grace_days: Optional[int] = None,
                         linked: Iterable[str] = (), env: Optional[Mapping[str, str]] = None, transport: Any = None) -> Dict[str, Any]:
    """Expected occurrences against the booked payments (8.2-8.3): `{matches[], unmatched_occurrences[], unmatched_txs[], engine}`. `occurrences` are the JSON
    shape of the op (ISO dates). A bad value is a ValueError. A suggestion unless `auto`; nothing here writes."""
    params: Dict[str, Any] = {"auto": bool(auto), "linked": sorted(set(linked))}
    if grace_days is not None:
        params["grace_days"] = grace_days
    occs = [dict(o) for o in occurrences]
    CE.clean({"occurrences": occs, "params": params})            # validates the same way on both engines
    url = _url(env)
    if url:
        got = await _post(url, {"op": "expected_match", "today": today.isoformat(), "occurrences": occs, "txs": _txs(txs), "params": params}, transport)
        if got is not None and isinstance(got.get("matches"), list):
            return {**got, "engine": "rust"}
    return {**CE.expected_match({"today": today, "occurrences": occs, "txs": list(txs), "params": params}), "engine": "python"}


async def reserve_plan(today: date, params: Mapping[str, Any], *, env: Optional[Mapping[str, str]] = None, transport: Any = None) -> Dict[str, Any]:
    """The reserve plan (6, 10.4): `{reserves[], buckets[], irregular{}, estimate, engine}`. A bad value is a ValueError. Arithmetic on what the caller supplies."""
    p = dict(params)
    CR.clean(p)                                                   # validates the same way on both engines
    url = _url(env)
    if url:
        got = await _post(url, {"op": "cf_reserve_plan", "today": today.isoformat(), "params": p}, transport)
        if got is not None and isinstance(got.get("reserves"), list):
            return {**got, "engine": "rust"}
    return {**CR.reserve_plan(today, p), "engine": "python"}


def _info(info: Mapping[str, S.MerchantInfo]) -> Dict[str, Dict[str, Any]]:
    return {k: {"id": v.id, "name": v.name, "kind": v.kind, "service_group": v.service_group, "category": v.category, "person_defined": v.person_defined}
            for k, v in sorted(info.items())}


async def recurring(txs: Sequence[PlanTx], today: date, info: Optional[Mapping[str, S.MerchantInfo]] = None, params: Optional[Mapping[str, Any]] = None, *,
                    env: Optional[Mapping[str, str]] = None, transport: Any = None) -> Dict[str, Any]:
    """The annual and irregular candidates and the regularity profiles (`subscriptions` op, `annual_mode: drift`): `{streams, irregular, regularity, engine}`.
    A bad parameter is a ValueError. Candidates are facts: nothing here moves a number or creates a reserve."""
    p = CA.clean_params({**dict(params or {}), "annual_mode": "drift"})
    info = dict(info or {})
    url = _url(env)
    if url:
        body = {"op": "subscriptions", "today": today.isoformat(), "txs": _txs(txs), "merchants": _info(info),
                **{k: p[k] for k in ("annual_mode", "history_months", "drift_band_bp", "anchor_days", "irregular")}}
        got = await _post(url, body, transport)
        if got is not None and isinstance(got.get("annual"), dict):
            return {**got["annual"], "engine": "rust"}
    block = CA.annual_block(txs, today, info, S.detect(txs, today, info), p)
    return {**(block or {"streams": [], "irregular": [], "regularity": []}), "engine": "python"}
