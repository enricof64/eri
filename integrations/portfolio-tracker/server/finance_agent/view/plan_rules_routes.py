# SPDX-License-Identifier: MPL-2.0
"""Plan routes of slices B3 and B4 (SPEC 943.10): rules, subscriptions, merchant lookup.

Hidden JSON for the screens (prefix /app/view/v1): `rules`, `subscriptions`, `merchants/lookup` (POST: reads, but may reach the web
through the injected search). Two VISIBLE read-only agent operations: `native_subscriptions` and `native_merchant_lookup` (plain text,
no approval). Each answers 404 unless FINANCE_PLAN_ENABLED + the slice flag + the caller's own switch are on. The caller is the signed
identity; nobody reads another person's rules or definitions. The web search and the summarising model are NOT wired here: they are
read from `app.state.plan_search` and `app.state.plan_summarise` (None = «not available», never a live call)."""
from __future__ import annotations

import logging
from datetime import date
from typing import Any, Dict, List

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel, ConfigDict, Field

from .. import fmt
from ..identity import Caller
from ..plan import ops_rules, read_rules, read_subs, registry, runtime
from ..plan.lookup import Lookup
from ..plan.merchants import normalise
from ..plan.types import PlanTx, to_plan_txs
from . import routes as R

router = APIRouter(prefix="/app/view/v1", include_in_schema=False)
visible = APIRouter()
log = logging.getLogger("finance-agent.view.plan-rules")


async def _caller(request: Request) -> Caller:
    return R._A().identity.identify(request)


def _gate(feature: str):
    async def dep(request: Request, who: Caller = Depends(_caller)):
        await R._on(request)
        await runtime.gate(request, who.user, feature)
    return dep


async def _txs(request: Request, who: Caller, months: int = 14) -> List[PlanTx]:
    A = R._A()
    t = A.oggi()
    txs, _, _ = await A._load_txs(request, who, A._month_start(t, months), t)
    import os
    return to_plan_txs(txs, os.environ.get("FINANCE_BASE_CURRENCY") or "EUR")


async def _store(request: Request, name: str):
    return await runtime.store(request, name, registry.FACTORIES[name])


@router.get("/rules", dependencies=[Depends(_gate("RULES"))])
async def rules(request: Request, who: Caller = Depends(_caller)) -> Dict[str, Any]:
    st = await _store(request, "rules")
    txs = await _txs(request, who)
    return {**await read_rules.rules_view(st, who.user, txs), "suggestions": (await read_rules.suggestions_view(st, who.user))["suggestions"]}


async def _shares(request: Request, who: Caller) -> Dict[str, Any]:
    from . import recurring_shares
    return await recurring_shares.load(request, who.user, R._A().oggi())


@router.get("/subscriptions", dependencies=[Depends(_gate("SUBSCRIPTIONS"))])
async def subscriptions(request: Request, state: str = Query("", pattern="^(|active|maybe|paused|ended|dismissed)$"),
                        who: Caller = Depends(_caller)) -> Dict[str, Any]:
    return await read_subs.subscriptions_view(await _store(request, "subs"), who.user, await _txs(request, who), R._A().oggi(), state,
                                              shares=await _shares(request, who))


class LookupIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=80)
    word: str = Field(default="subscription", pattern="^(subscription|company)$")


async def _lookup(request: Request, who: Caller, name: str, word: str = "subscription") -> Dict[str, Any]:
    s = await runtime.person_setting(request, who.user)
    m = normalise(name)
    st = request.app.state
    lk = Lookup(await _store(request, "subs"), getattr(st, "plan_search", None), getattr(st, "plan_summarise", None))
    from ..plan import flags
    allow = s.lookup_allowed and flags.feature("WEB_LOOKUP")
    res = await lk.resolve(who.user, m.key, m.display or name.strip(), allow, word)
    if lk.sent:
        log.info("plan: one merchant lookup made")              # never the name in a log line
    return res


@router.post("/merchants/lookup", dependencies=[Depends(_gate("SUBSCRIPTIONS"))])
async def merchants_lookup(body: LookupIn, request: Request, who: Caller = Depends(_caller)) -> Dict[str, Any]:
    return await _lookup(request, who, body.name, body.word)


# ── visible, read-only agent operations (text) ──────────────────────────────

@visible.get("/native/subscriptions", operation_id="native_subscriptions", response_class=PlainTextResponse,
             dependencies=[Depends(R._caller), Depends(_gate("SUBSCRIPTIONS"))],
             summary="Recurring payments and subscriptions detected from the person's bank movements, with yearly cost, events (price change, late, overlap, renewal) and options to look at")
async def native_subscriptions(request: Request, state: str = Query("", pattern="^(|active|maybe|paused|ended|dismissed)$"),
                               who: Caller = Depends(_caller)):
    v = await read_subs.subscriptions_view(await _store(request, "subs"), who.user, await _txs(request, who), R._A().oggi(), state,
                                           shares=await _shares(request, who))
    lines = [f"Recurring payments as of {v['as_of']}: {len(v['items'])} active, {len(v['maybe'])} maybe. Active yearly total {v['yearly_total']:.2f}.", v["basis"]]
    for r in v["items"][:25]:
        lines.append(f"- {r['name']} [{r['sid']}]: {r['amount']:.2f} {r['cadence']} (yearly {r['yearly']:.2f}), next {r['next_due'] or '?'}, "
                     f"state {r['state']}" + (f", {r['kind']}" if r["kind"] else "")
                     + (f", your share {r['share_percent']:g}% of {r['total_amount']:.2f}" if r.get("share_percent", 100.0) < 100.0 else "")
                     + (", late (expected " + r["expected_on"] + ")" if r.get("overdue") else ""))
    for r in v["maybe"][:10]:
        lines.append(f"- maybe: {r['name']} [{r['sid']}]: {r['amount']:.2f} {r['cadence']}")
    for e in v["events"][:15]:
        lines.append(f"* {e['kind']}: {e['basis']}")
    if v["optimisation"]:
        for o in v["optimisation"]["ranking"][:5]:
            for f in o["flags"]:
                lines.append(f"* option: {o['name']}: {f['flag']} ({f['basis']})" + (f" source {f['source']['title']} {f['source']['fetched_at'][:10]}" if f.get("source") else ""))
    lines.append("To change one, ask for a card (finance_rule_write subscription_set with the [sid]); nothing here cancels anything.")
    return PlainTextResponse(fmt.clip("\n".join(lines)))


@visible.get("/native/merchant-lookup", operation_id="native_merchant_lookup", response_class=PlainTextResponse,
             dependencies=[Depends(R._caller), Depends(_gate("SUBSCRIPTIONS"))],
             summary="What a merchant is: the person's own definition, a cached or cited web answer, or unknown. Only the merchant name can reach the web")
async def native_merchant_lookup(request: Request, name: str = Query(..., min_length=1, max_length=80), who: Caller = Depends(_caller)):
    r = await _lookup(request, who, name)
    if r["status"] in ("unknown", "never_looked_up"):
        return PlainTextResponse(f"Unknown: {r.get('reason', '')}. Ask the person what this payment is; do not guess.")
    src = "; ".join(f"{s.get('title', '')} ({s.get('url', '')}, {str(s.get('fetched_at', ''))[:10]})" for s in r.get("sources", []))
    return PlainTextResponse(fmt.clip(f"{r['name']}: {r.get('what_it_is') or 'no description'} (kind {r.get('kind')}, source: {r['status']}"
                                      f"{', stale' if r.get('stale') else ''}). Sources: {src or 'the person'}"))


def install_visible(app: Any) -> None:
    """Registered on the app itself; LISTED in the OpenAPI document only while the plan is on (see `plan_install`)."""
    from . import plan_install
    plan_install.install(app, visible)
