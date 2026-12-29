# SPDX-License-Identifier: MPL-2.0
"""`/v1/finance/view/*` (SPEC §900): the finance read contract for the screens.

The screens (web, Android, iOS) never talk to the finance service. brain-assist
forwards each GET to finance-agent's `/app/view/v1/*` (hidden from its OpenAPI
document, so not agent tools) with the CALLER's identity: the signed
`X-Brain-Identity` and, when they linked it, THEIR OWN Wealthfolio connector,
exactly the headers an ERI Finance tool call carries (`broker.headers_for`).
Never anybody else's: the bank accounts a person sees are decided by the
operator's scope file on the finance side, their portfolio by their own connector.

Which finance-agent: the registered tool server whose URL is `FINANCE_VIEW_BASE`
(for example `http://finance-agent:8000`); its API key is the one stored,
encrypted, on that record. OFF unless `FINANCE_VIEW_ENABLED` is truthy: with the
flag off every route answers 404 `finance.view_disabled`. Read-only by design:
only GET is forwarded and only the paths below, with ONE exception (SPEC §917): `PUT /household/consent`, the
person's own sharing switch for the household view (`{"include": bool}`), which only ever acts on the caller.
"""
from __future__ import annotations

import json
import logging
import os
import re
from typing import Any, Dict, Optional, Tuple
from urllib.parse import urlencode

import httpx
from fastapi import APIRouter, Depends, Request

from .. import http
from ..auth import Principal
from .guard import require_finance_principal
from ..errors import ApiError
from ..mcp_client import broker, registry, store, userconn

log = logging.getLogger("brain-assist.finance")

router = APIRouter(prefix="/v1/finance/view")
TIMEOUT_S = 25.0
UPSTREAM = "/app/view/v1"
# the whole surface: the contract's GETs and nothing else
PATH_RX = re.compile(
    r"^(status|schema|overview|net-worth|allocation|accounts|movers|goals|cashflow|categories|sankey|recurring|"
    r"budget|attention|household|household/split|native/institutions|native/connections|native/portfolio/status|native/plan/setting|transfers|cashflow/(status|period|roles|transfers|recurring|occurrences|reserves|spendable|forecast|allocation|report|activities|role-report|tax)|cashflow/activities/[0-9]{1,9}/(ledger|plan)|envelopes|daily-spend|waterfall|daily-spend/day|affordability|rules|subscriptions|books/(accounts|securities|security-links|sale-matches|categories|classification|attribution)|assets|liabilities|assets/[A-Za-z0-9_.\-]{1,100}|assets/[A-Za-z0-9_.\-]{1,100}/(valuations|profitability|transactions|documents|stake|shareholder-loans)|entities|entities/[A-Za-z0-9_.\-]{1,100}|entities/[A-Za-z0-9_.\-]{1,100}/(register|accounts)|accounts/[A-Za-z0-9_.\-]{1,100}/(investment|bank))$")
QUERY_KEYS = ("status", "period", "dimension", "dal", "al", "ambito", "conto", "q", "category", "direction", "limit",
              "offset", "month", "day", "top", "country", "amount", "date", "with_income", "envelope", "state", "from", "to", "confirmed", "asset",
              "tolerance", "window", "ids", "days", "months", "year")


def enabled() -> bool:
    return (os.environ.get("FINANCE_VIEW_ENABLED") or "").strip().lower() in ("1", "true", "yes", "on")


def _server() -> Optional[Dict[str, Any]]:
    base = (os.environ.get("FINANCE_VIEW_BASE") or "").strip()
    if not base:
        return None
    try:
        for s in store.all_enabled():
            if broker._matches(str(s.get("url") or ""), base):
                return s
    except Exception:  # noqa: BLE001 - an unreadable registry is "not available", not a crash
        log.warning("finance view: tool-server store unreadable")
    return None


async def _target(p: Principal) -> Tuple[str, Dict[str, str]]:
    return await target_for(p.user_id)


async def target_for(user_id: str) -> Tuple[str, Dict[str, str]]:
    """The finance service and the headers of ONE person's call (also used by the approved writes, SPEC §919)."""
    s = _server()
    if s is None:
        raise ApiError(501, "finance.unavailable", "no ERI Finance service is registered for the screens on this server")
    base = (os.environ.get("FINANCE_VIEW_BASE") or "").strip().rstrip("/")
    try:
        auth = dict(registry.endpoint(s).headers)
        # connector optional: a person without Wealthfolio still gets the bank side (the service answers per route)
        mine = await broker.headers_for(s, user_id, connector_optional=True)
    except userconn.Unavailable:
        raise ApiError(503, "finance.unavailable", "the connector registry is not reachable")
    except Exception as e:  # noqa: BLE001
        log.warning("finance view: cannot build the call (%s)", type(e).__name__)
        raise ApiError(502, "finance.provider_error", "ERI Finance is not reachable")
    return base, {**auth, **mine}


def _detail(r: httpx.Response) -> str:
    try:
        d = r.json().get("detail")
    except ValueError:
        d = None
    return str(d)[:300] if isinstance(d, str) and d else f"HTTP {r.status_code}"


def _raise(r: httpx.Response) -> None:
    d = _detail(r)
    if r.status_code == 404:
        if "FINANCE_ASSETS_ENABLED" in d:
            raise ApiError(404, "finance.asset_disabled", "the assets («Beni») read is not enabled on the finance service")
        if "entity_disabled" in d:                                          # SPEC 926: participations are off on the finance service
            raise ApiError(404, "finance.entity_disabled", "participations are not enabled on the finance service")
        if "entity_not_found" in d:
            raise ApiError(404, "finance.entity_not_found", "no such entity")
        if "asset_not_found" in d:
            raise ApiError(404, "finance.asset_not_found", "no such asset")
        if "not enabled" in d:
            raise ApiError(404, "finance.view_disabled", "the finance screens are not enabled on the finance service")
        raise ApiError(404, "finance.not_found", d)
    if r.status_code in (400, 422):
        if "asset_link_invalid" in d:                                       # SPEC 922.1: a stable code for the screens
            raise ApiError(422, "finance.asset_link_invalid", d)
        for code in ("entity_register_invalid", "stake_invalid"):          # SPEC 926.1: stable codes, no figure in them
            if code in d:
                raise ApiError(422, "finance." + code, "the request is not valid")
        raise ApiError(422, "finance.invalid", d)
    if r.status_code == 401 and "not linked" in d:
        raise ApiError(409, "finance.not_linked", "Wealthfolio is not linked for you: Settings → Connected modules")
    if r.status_code == 403 and "entity_forbidden" in d:
        raise ApiError(403, "finance.entity_forbidden", "that row of the register is not yours to edit")
    if r.status_code == 403:
        raise ApiError(409, "finance.no_bank_accounts", "no bank account is enabled for you on this server")
    raise ApiError(502, "finance.provider_error", "ERI Finance refused the request" if r.status_code in (401, 403) else d)


async def _call(p: Principal, path: str, params: Dict[str, str], method: str = "GET",
                body: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    base, headers = await _target(p)
    url = base + UPSTREAM + "/" + path
    if params:
        url += "?" + urlencode(params)
    try:
        r = await http.client().request(method, url, headers={"Accept": "application/json", **headers}, json=body,
                                        timeout=TIMEOUT_S)
    except httpx.TimeoutException:
        raise ApiError(504, "finance.timeout", "ERI Finance did not answer in time")
    except httpx.HTTPError as e:
        raise ApiError(502, "finance.provider_error", f"ERI Finance unreachable ({type(e).__name__})")
    if r.status_code >= 400:
        _raise(r)
    try:
        d = r.json()
    except ValueError:
        raise ApiError(502, "finance.provider_error", "unreadable answer from ERI Finance")
    if not isinstance(d, dict):
        raise ApiError(502, "finance.provider_error", "unreadable answer from ERI Finance")
    return d


def _params(request: Request) -> Dict[str, str]:
    out: Dict[str, str] = {}
    for k in QUERY_KEYS:
        v = request.query_params.get(k)
        if v is not None:
            out[k] = v[:120]
    return out


@router.get("/status")
async def status(p: Principal = Depends(require_finance_principal)):
    """Whether the screens apply to this person. `{available, enabled, reason, contract_version?, provider?, mode?, periods?, capabilities?}`."""
    if not enabled():
        return {"available": False, "enabled": False, "reason": "finance.view_disabled"}
    try:
        d = await _call(p, "status", {})
    except ApiError as e:
        return {"available": False, "enabled": False, "reason": e.code}
    from . import screen_writes, writes as finance_writes  # SPEC §919, §949: imported here, they import this module
    # `enabled` is what the apps read (contract: `FinanceStatus.enabled`); `available` stays for the web page. Both say the same thing.
    out = {"available": True, "enabled": True, "reason": d.get("reason"), "contract_version": d.get("contract_version"),
           "provider": d.get("provider"), "mode": d.get("mode"), "periods": d.get("periods") or [], "capabilities": {**(d.get("capabilities") or {}), "app_writes": finance_writes.enabled(),
                                                         **({"app_screen_writes": True} if screen_writes.enabled() else {})}}
    if d.get("portfolio"):
        out["portfolio"] = d["portfolio"]
    return out


@router.put("/household/consent")
async def household_consent(request: Request, p: Principal = Depends(require_finance_principal)):
    """The caller turns their own sharing for the household view on or off. The identity is the signed one: the body
    names nobody, and a body with anything but `include` is refused by the finance service (422)."""
    if not enabled():
        raise ApiError(404, "finance.view_disabled", "the finance screens are not enabled on this server")
    try:
        body = await request.json()
    except ValueError:
        raise ApiError(422, "finance.invalid", "a JSON body {\"include\": true|false} is expected")
    if not isinstance(body, dict) or set(body) != {"include"} or not isinstance(body["include"], bool):
        raise ApiError(422, "finance.invalid", "a JSON body {\"include\": true|false} is expected")
    return await _call(p, "household/consent", {}, method="PUT", body=body)


# SPEC §920: the household's shared expenses, rule and settle-up. Each write acts only on the signed caller inside the household the operator
# configured; none moves money, so none asks for a card. Only these paths are forwarded, with a small JSON object (the finance service
# validates every field and refuses extra ones).
HOUSEHOLD_WRITES = (
    ("PUT", re.compile(r"^household/split/settings$")), ("POST", re.compile(r"^household/split/settings/agree$")),
    ("PUT", re.compile(r"^household/split/income$")), ("POST", re.compile(r"^household/common$")),
    ("DELETE", re.compile(r"^household/common/[0-9]{1,9}$")), ("POST", re.compile(r"^household/split/settle$")),
    ("DELETE", re.compile(r"^household/split/settle/[0-9]{1,9}$")))


@router.api_route("/household/{path:path}", methods=["PUT", "POST", "DELETE"])
async def household_write(path: str, request: Request, p: Principal = Depends(require_finance_principal)):
    if not enabled():
        raise ApiError(404, "finance.view_disabled", "the finance screens are not enabled on this server")
    full = "household/" + path.strip("/")
    if not any(request.method == m and rx.match(full) for m, rx in HOUSEHOLD_WRITES):
        raise ApiError(404, "finance.not_found", "unknown finance view")
    body: Optional[Dict[str, Any]] = None
    if request.method != "DELETE":
        raw = await request.body()
        if len(raw) > 8192:
            raise ApiError(413, "finance.invalid", "the request is too large")
        try:
            body = json.loads(raw or b"null")
        except ValueError:
            raise ApiError(422, "finance.invalid", "a JSON object body is expected")
        if not isinstance(body, dict):
            raise ApiError(422, "finance.invalid", "a JSON object body is expected")
    return await _call(p, full, {}, method=request.method, body=body)


@router.get("/{path:path}")
async def view(path: str, request: Request, p: Principal = Depends(require_finance_principal)):
    """One read of the contract (`/net-worth?period=1M`, `/accounts/<id>/bank?q=...`, `/sankey?...`)."""
    if not enabled():
        raise ApiError(404, "finance.view_disabled", "the finance screens are not enabled on this server")
    path = path.strip("/")
    if not PATH_RX.match(path):
        raise ApiError(404, "finance.not_found", "unknown finance view")
    return await _call(p, path, _params(request))
