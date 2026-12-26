# SPDX-License-Identifier: MPL-2.0
"""ERI Finance plan layer routes (SPEC 943.10): the transfers list and the approved-write family `native/plan/{prepare,write}`.

HIDDEN from the OpenAPI document (none is an agent tool; the agent's reads are the visible `native_*` operations of the slices and its
writes are cards in brain-assist). Every route acts ONLY for the caller (signed identity), answers 404 unless the master flag, the
slice flag and the caller's own switch are on. `prepare` validates and returns the current revision plus a safe preview; `write`
executes frozen arguments and refuses (409) when the revision moved (SPEC 943.11). A screen's direct edit calls `write` with the
current `rev`; with `require_cards` on in the person's settings only a card (brain-assist) may write."""
from __future__ import annotations

import logging
from typing import Any, Dict

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field

from ..identity import Caller
from ..native.store import StoreError
from ..plan import cardproof, loaders, read_transfers, registry, runtime, transfer_service as S
from ..plan import ops_activity, ops_allocation, ops_cashflow, ops_goals, ops_plan, ops_rules, ops_transfers  # noqa: F401  register the ops and their stores
from ..plan.opsbase import Ctx, OpError, StaleRequest
from . import routes as R

router = APIRouter(prefix="/app/view/v1", include_in_schema=False)
visible = APIRouter()
log = logging.getLogger("finance-agent.view.plan")


async def _caller(request: Request) -> Caller:
    return R._A().identity.identify(request)


async def _on(request: Request) -> None:
    await R._on(request)


@router.get("/transfers", dependencies=[Depends(_on)])
async def transfers(request: Request, who: Caller = Depends(_caller)) -> Dict[str, Any]:
    setting = await runtime.gate(request, who.user, "TRANSFERS")
    A = R._A()
    t = A.oggi()
    from datetime import timedelta
    rows, _stats, _c = await A._load_txs(request, who, t - timedelta(days=S.T.Params().horizon_days + 30), t)
    store = await loaders.link_store(request)
    accts = await loaders.accounts_of(request, who.user)
    return await read_transfers.transfers_view(who.user, rows, accts, store, setting, t, S.params_from_env())


class OpIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    operation: str = Field(max_length=40)
    args: Dict[str, Any] = Field(default_factory=dict)
    via: str = Field(default="screen", pattern="^(screen|card)$")     # a CLAIM: a write only counts as a card with the proof of brain-assist (cardproof)


FEATURE_OF = {"transfer": "TRANSFERS", "limit": "ENVELOPES", "rollover": "ENVELOPES", "plan": "ENVELOPES", "rule": "RULES",
              "category": "RULES", "merchant": "SUBSCRIPTIONS", "subscription": "SUBSCRIPTIONS", "role": "CASHFLOW", "income": "CASHFLOW", "recurring": "CASHFLOW", "occurrence": "CASHFLOW", "reserve": "CASHFLOW", "earmark": "CASHFLOW", "pair": "CASHFLOW", "goal": "CASHFLOW", "debt": "CASHFLOW", "allocation": "CASHFLOW", "alert": "CASHFLOW", "activity": "CASHFLOW", "credit": "CASHFLOW"}
PART_OF = {"recurring": "RESERVES", "occurrence": "RESERVES", "reserve": "RESERVES", "earmark": "RESERVES", "goal": "PLAN", "debt": "PLAN", "alert": "ALERTS", "allocation": "PLAN", "activity": "ACTIVITY", "credit": "PLAN"}              # the cash-flow part an op needs besides the layer itself (default ROLES)


OP_PART = {"debt_plan_set": "APPENDIX"}             # CF13: the debt what-if is its own part; it needs the person's switch and does not change `D`


def _part(operation: str) -> str:
    return OP_PART.get(operation) or PART_OF.get(operation.split("_", 1)[0], "ROLES")


def _op(body: OpIn):
    op = registry.OPS.get(body.operation)
    if op is None:
        raise HTTPException(422, "unknown operation")
    return op, ("MASTER" if body.operation == "plan_setting_set" else FEATURE_OF.get(body.operation.split("_", 1)[0], "ENVELOPES"))


async def _gate(request: Request, person: str, feature: str, part: str = "ROLES"):
    """`MASTER`: only the master flag (the person's switch itself is written by plan_setting_set, so it cannot require itself)."""
    if feature == "MASTER":
        from ..plan import flags
        if not flags.master():
            raise HTTPException(404, "the plan is not enabled on this server (FINANCE_PLAN_ENABLED)")
        return await runtime.person_setting(request, person)
    s = await runtime.gate(request, person, feature)
    if feature == "CASHFLOW":                       # the cash-flow writes need the person's own switch and the ROLES part as well
        from ..plan import flags
        if not (s.cashflow_enabled and flags.cashflow_part(part)):
            raise HTTPException(404, "the cash-flow layer is not turned on for this person")
    return s


PRIVILEGED_SETTINGS = ("enabled", "require_cards", "cashflow_enabled", "lookup_allowed", "transfers_auto")   # the person's own switches: only `PUT native/plan/setting`


def _card(body: OpIn, request: Request, who: Caller) -> bool:
    """A write is a card only when the caller PROVES it (HMAC of brain-assist over the person, the operation and the frozen arguments)."""
    return body.via == "card" and cardproof.valid(request.headers, who.user, body.operation, body.args)


def _split_rev(args: Dict[str, Any]):
    a = dict(args)
    return a, a.pop("rev", None)


@router.post("/native/plan/prepare", dependencies=[Depends(_on)])
async def plan_prepare(body: OpIn, request: Request, who: Caller = Depends(_caller)) -> Dict[str, Any]:
    op, feature = _op(body)
    await _gate(request, who.user, feature, _part(body.operation))
    ctx = Ctx(request=request, actor="agent_card" if _card(body, request, who) else "person")      # prepare writes nothing: the label only
    try:
        args, _ = _split_rev(body.args)
        clean = op.validate(args)
        prep = await op.prepare(ctx, who.user, clean)
    except OpError as e:
        raise HTTPException(422, str(e)[:200])
    except StaleRequest as e:
        raise HTTPException(409, str(e)[:200])
    return {"operation": op.name, "args": clean, "rev": prep.rev, "preview": prep.preview}


@router.post("/native/plan/write", dependencies=[Depends(_on)])
async def plan_write(body: OpIn, request: Request, who: Caller = Depends(_caller)) -> Dict[str, Any]:
    op, feature = _op(body)
    setting = await _gate(request, who.user, feature, _part(body.operation))
    card = _card(body, request, who)
    if body.via == "card" and not card:
        raise HTTPException(403, "a card write needs the proof of its approval")
    if not card and setting.require_cards:
        raise HTTPException(403, "this person requires a phone approval for every plan change")
    if card and body.operation == "plan_setting_set" and set(body.args) & set(PRIVILEGED_SETTINGS):
        raise HTTPException(403, "these switches are the person's own: they change them on their setup screen")
    ctx = Ctx(request=request, actor="agent_card" if card else "person")
    try:
        args, rev = _split_rev(body.args)
        if not isinstance(rev, str) or not rev.strip():
            raise HTTPException(422, "rev is required: ask `prepare` for the current revision first")
        clean = op.validate(args)
        clean["rev"] = rev
        done = await op.execute(ctx, who.user, clean)
        await (await runtime.settings_store(request)).audit("agent_card" if card else "person", who.user, f"{op.name}")
    except OpError as e:
        raise HTTPException(422, str(e)[:200])
    except StaleRequest as e:
        raise HTTPException(409, "the data changed since the request: " + str(e)[:160])
    return {"ok": True, "message": done}


class SettingIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    enabled: bool = None            # type: ignore[assignment]
    lookup_allowed: bool = None     # type: ignore[assignment]
    require_cards: bool = None      # type: ignore[assignment]
    transfers_auto: bool = None     # type: ignore[assignment]
    cashflow_enabled: bool = None   # type: ignore[assignment]   # docs/dev/eri-finance-cashflow.md CF0: the person's own cash-flow switch and knobs
    notify_trend: bool = None       # type: ignore[assignment]
    period_mode: str = None         # type: ignore[assignment]
    period_day: int = None          # type: ignore[assignment]   # CF1: the day of month of the manual period
    quiet_from: str = None          # type: ignore[assignment]
    quiet_to: str = None            # type: ignore[assignment]
    min_runway_periods: int = None  # type: ignore[assignment]   # CF4: paydays a reserve needs not to be «catch up»
    irregular_cap_bp: int = None    # type: ignore[assignment]   # CF4: the share of the monthly discretionary spend the irregular set-asides may take
    forecast_horizon_days: int = None  # type: ignore[assignment]   # CF5b: the default horizon of the forecast, 7 to 120
    month_mode: str = None          # type: ignore[assignment]   # CF5b: calendar or pay_aligned
    split_personal: bool = None     # type: ignore[assignment]   # CF5b: income and spending accounts as two pools in the forecast
    activity_sweep_cents: int = None  # type: ignore[assignment]  # CF5b: the monthly amount expected from the side activity (0 = off)
    tz: str = None                  # type: ignore[assignment]   # CF7 (9.5): the person's time zone for the quiet hours
    reserve_lead_days: int = None   # type: ignore[assignment]   # CF7: days before its due date a reserve behind its plan is nudged
    big_expense_ratio_bp: int = None  # type: ignore[assignment]  # CF7: the share of the monthly spendable above which an item is a big expense of the year view
    notify_reserve: bool = None     # type: ignore[assignment]   # CF7: the reserve nudges, off until turned on
    alert_short_days: int = None    # type: ignore[assignment]   # CF7: the thresholds of the trend alerts, the daily cap and the repeat delay
    alert_watch_days: int = None    # type: ignore[assignment]
    alert_final_days: int = None    # type: ignore[assignment]
    alert_last_days: int = None     # type: ignore[assignment]
    alert_daily_cap: int = None     # type: ignore[assignment]
    alert_repeat_days: int = None   # type: ignore[assignment]


@router.get("/native/plan/setting", dependencies=[Depends(_on)])
async def plan_setting_get(request: Request, who: Caller = Depends(_caller)) -> Dict[str, Any]:
    from dataclasses import asdict
    from ..plan import flags
    if not flags.master():
        raise HTTPException(404, "the plan is not enabled on this server (FINANCE_PLAN_ENABLED)")
    out = asdict(await runtime.person_setting(request, who.user))
    out.pop("person", None)
    return {"available": True, "features": {f.lower(): flags.feature(f) for f in flags.FEATURES}, **out}


@router.put("/native/plan/setting", dependencies=[Depends(_on)])
async def plan_setting_put(body: SettingIn, request: Request, who: Caller = Depends(_caller)) -> Dict[str, Any]:
    """The person's OWN switches, from their own Finance setup screen (never an agent write: the agent only proposes `transfers_auto`
    through the card op `transfer_auto_set`). Audited; turning the plan off hides everything again and deletes nothing."""
    from dataclasses import asdict
    from ..plan import flags
    if not flags.master():
        raise HTTPException(404, "the plan is not enabled on this server (FINANCE_PLAN_ENABLED)")
    patch = {k: v for k, v in body.model_dump().items() if v is not None}
    st = await runtime.settings_store(request)
    try:
        new = await st.put(who.user, patch)
        await st.audit("person", who.user, "setting:" + ",".join(sorted(patch)))
    except ValueError as e:
        raise HTTPException(422, str(e)[:160])
    out = asdict(new)
    out.pop("person", None)
    return out


# ── the visible read of the transfers queue (SPEC 943.10 `native_transfers_review`) ───────────────────────────────────────

from fastapi import Query  # noqa: E402
from fastapi.responses import PlainTextResponse  # noqa: E402


@visible.get("/native/plan/transfers-review", operation_id="native_transfers_review", response_class=PlainTextResponse,
             dependencies=[Depends(R._caller)],
             summary="Transfers between the person's own accounts: suggested pairs waiting for a decision (with the movement ids a write needs), linked pairs, rules")
async def native_transfers_review(request: Request, state: str = Query("", pattern="^(|queue|linked|rules)$"), limit: int = Query(15, ge=1, le=40),
                                  who: Caller = Depends(_caller)) -> PlainTextResponse:
    d = await transfers(request, who)
    L = [f"Transfers between the person's own accounts (auto-linking {'on' if d['auto_link'] else 'off'}): {d['counts']['linked']} linked, "
         f"{d['counts']['queue']} waiting, {d['counts']['rules']} rule(s). {d['basis']}."]
    if state in ("", "queue"):
        for c in d["queue"][:limit]:
            for k, opt in enumerate(c["options"][:2]):
                for p in opt:
                    L.append(f"- {c['why']}{' option ' + str(k + 1) if len(c['options']) > 1 else ''}: out {p['out']['amount']} on {p['out']['day']} "
                             f"[{p['out']['id']}] -> in {p['in']['amount']} on {p['in']['day']} [{p['in']['id']}], score {p['score']}, {p['kind']}")
    if state in ("", "linked"):
        for l in d["linked"][:limit]:
            L.append(f"- linked #{l['id']} ({l['status']}, by {l['decided_by']}): {l['amount']} on {l['out_day']}")
    if state in ("", "rules"):
        for r in d["rules"][:limit]:
            L.append(f"- rule #{r['id']}: {r['from']} -> {r['to']}" + (f", {r['amount']}" if r["amount"] else "") + (f", {r['cadence']}" if r["cadence"] else ""))
    if d["unallocated_card_settlements"]:
        L.append(f"{len(d['unallocated_card_settlements'])} card settlement(s) with no card account connected stay counted as spending: suggest connecting or importing the card.")
    L.append("Nothing was changed. To act, use finance_transfer_write with these ids; the person approves on their phone.")
    return PlainTextResponse("\n".join(L)[:3800])


def install_visible(app: Any) -> None:
    from . import plan_install
    plan_install.install(app, visible)
