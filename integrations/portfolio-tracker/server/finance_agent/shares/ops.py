# SPDX-License-Identifier: MPL-2.0
"""The approved writes of shared ownership, on the `Op` shape of the plan layer (`plan/opsbase.py`): `prepare` validates, reads the revision and returns a
generic preview; `execute` re-reads it and raises `StaleRequest` when it moved. Every op is idempotent. Messages are STABLE CODES or generic sentences: never
a name, a label, a percentage or an amount (a card travels in a push). Accepting, declining or revoking a share is the person's own screen: it is NOT in
`AGENT_OPS`, so no agent card can consent for anybody."""
from __future__ import annotations

import hashlib
from datetime import date
from fractions import Fraction
from typing import Any, Dict, Optional

from ..assets import model as M
from ..assets.ops_assets import _only, _val, today
from ..native.store import StoreError
from ..plan.opsbase import Ctx, Op, OpError, Prepared, StaleRequest
from . import calc, machine
from .model import FLOW_KINDS, KINDS, REFS, ShareError, new_id
from .store import ShareStore


def _w(fn):
    async def run(*a, **k):
        try:
            return await fn(*a, **k)
        except (ValueError, ShareError, StoreError) as e:
            raise OpError(str(e)[:80]) from None
    return run


async def _s(ctx: Ctx) -> ShareStore:
    return await ctx.get("shares")


def _id(v: Any, field_: str) -> str:
    s = str(v or "").strip()
    if not M.ID.match(s):
        raise ValueError(f"{field_} is required")
    return s


def _share_args(a: Dict[str, Any]):
    pct_, units = a.get("percent"), a.get("units")
    if (pct_ in (None, "")) == (units in (None, "")):
        raise ValueError("give a percent or a quota, one of the two")
    return (calc.percent_of(pct_) if pct_ not in (None, "") else None), (calc.units_of(units) if units not in (None, "") else None)


async def _prep(ctx: Ctx, person: str, item_id: Optional[str], preview: str) -> Prepared:
    return Prepared(rev=await (await _s(ctx)).rev(person, item_id) if item_id else "new", preview=preview)


async def _fresh(ctx: Ctx, person: str, item_id: str, a: Dict[str, Any]) -> None:
    if a.get("rev") and a["rev"] != await (await _s(ctx)).rev(person, item_id):
        raise StaleRequest("the shared item changed since the request")


def _det(prefix: str, *parts: Any) -> str:
    return prefix + "_" + hashlib.sha1("|".join(str(p) for p in parts).encode()).hexdigest()[:12]


# ── the item ────────────────────────────────────────────────────────────────

def _v_item(a):
    a = _only(a, {"label", "kind", "currency", "percent", "units", "units_total", "value", "value_date"}, {"label", "kind", "currency"})
    M.text(a["label"], "label", 120)
    if a["kind"] not in KINDS:
        raise ValueError("kind: " + " | ".join(KINDS))
    M.currency(a["currency"])
    _share_args(a)
    if a.get("units_total") not in (None, ""):
        calc.units_of(a["units_total"])
    if a.get("value") not in (None, ""):
        calc.cents_of(a["value"])
        M.day(a.get("value_date"), "value_date")
    return a


@_w
async def _p_item(ctx, person, a):
    return Prepared(rev="new:" + new_id("si"), preview="Record an item that you hold together with somebody else, with your own share of it.")


@_w
async def _x_item(ctx, person, a):
    t = today(ctx)
    rev = str(a.get("rev") or "")
    # a frozen id from `prepare` makes a replay idempotent; without one every create is a NEW item (two genuine items may share a label)
    item_id = rev[4:] if rev.startswith("new:") and M.ID.match(rev[4:]) and rev[4:].startswith("si_") else new_id("si")
    pct_, units = _share_args(a)
    b = machine.create_item(person, item_id, a["kind"], a["label"], M.currency(a["currency"]), t, pct_, units,
                            calc.units_of(a["units_total"]) if a.get("units_total") not in (None, "") else None)
    s = await _s(ctx)
    await s.create(person, b)
    if a.get("value") not in (None, ""):
        c, d = calc.cents_of(a["value"]), M.day(a.get("value_date"), "value_date") or t
        await s.mutate(person, item_id, lambda x: machine.add_value(x, person, d, c, t))
    return "Shared item recorded."


# ── the total ───────────────────────────────────────────────────────────────

def _v_value(a):
    a = _only(a, {"item", "amount", "on_date"}, {"item", "amount"})
    _id(a["item"], "item")
    calc.cents_of(a["amount"])
    M.day(a.get("on_date"), "on_date")
    return a


@_w
async def _p_value(ctx, person, a):
    return await _prep(ctx, person, a["item"], "Publish the current total of a shared item; the people who share it will see it.")


@_w
async def _x_value(ctx, person, a):
    await _fresh(ctx, person, a["item"], a)
    t = today(ctx)
    await (await _s(ctx)).mutate(person, a["item"], lambda b: machine.add_value(b, person, M.day(a.get("on_date"), "on_date") or t, calc.cents_of(a["amount"]), t))
    return "Total recorded."


def _v_vprop(a):
    a = _only(a, {"item", "amount", "on_date"}, {"item", "amount"})
    _id(a["item"], "item")
    calc.cents_of(a["amount"])
    M.day(a.get("on_date"), "on_date")
    return a


@_w
async def _p_vprop(ctx, person, a):
    return await _prep(ctx, person, a["item"], "Propose a new total of a shared item: it changes nothing until the author accepts it.")


@_w
async def _x_vprop(ctx, person, a):
    await _fresh(ctx, person, a["item"], a)
    t = today(ctx)
    d, c = M.day(a.get("on_date"), "on_date") or t, calc.cents_of(a["amount"])
    pid = _det("vp", a["item"], person, d, c)
    await (await _s(ctx)).mutate(person, a["item"], lambda b: machine.propose_value(b, person, d, c, t, pid))
    return "Proposal sent."


def _v_vresp(a):
    a = _only(a, {"item", "proposal", "accept"}, {"item", "proposal"})
    _id(a["item"], "item")
    _id(a["proposal"], "proposal")
    if not isinstance(a.get("accept"), bool):
        raise ValueError("accept is true or false")
    return a


@_w
async def _p_vresp(ctx, person, a):
    return await _prep(ctx, person, a["item"], "Accept or reject a proposed total of a shared item.")


@_w
async def _x_vresp(ctx, person, a):
    await _fresh(ctx, person, a["item"], a)
    t = today(ctx)
    await (await _s(ctx)).mutate(person, a["item"], lambda b: machine.respond_value(b, person, a["proposal"], a["accept"], t))
    return "Total accepted." if a["accept"] else "Proposal rejected."


def _v_request(a):
    a = _only(a, {"item", "percent", "units", "valid_from"}, {"item", "valid_from"})
    _id(a["item"], "item")
    _share_args(a)
    M.day(a["valid_from"], "valid_from", allow_none=False)
    return a


@_w
async def _p_request(ctx, person, a):
    return await _prep(ctx, person, a["item"], "Propose a change of your own share: it holds only when the author accepts it.")


@_w
async def _x_request(ctx, person, a):
    await _fresh(ctx, person, a["item"], a)
    t = today(ctx)
    pct_, units = _share_args(a)
    sid = _det("sh", a["item"], person, a.get("percent"), a.get("units"), a["valid_from"], "req")
    await (await _s(ctx)).mutate(person, a["item"], lambda b: machine.request_change(b, person, t, M.day(a["valid_from"], "valid_from", False), percent=pct_, units=units, share_id=sid))
    return "Proposal sent."


# ── shares and consent ──────────────────────────────────────────────────────

def _v_share(a):
    a = _only(a, {"item", "person", "label", "holder", "percent", "units", "valid_from"}, {"item"})
    _id(a["item"], "item")
    _share_args(a)
    if a.get("person"):
        p = str(a["person"]).strip().lower()
        if not M.ID.match(p) or a.get("label"):
            raise ValueError("person is a Brain user name; a label is for an external holder only")
    if a.get("label"):
        M.text(a["label"], "label", 80)
    if a.get("holder") and not str(a["holder"]).startswith("x:"):
        raise ValueError("holder is an external holder key")
    M.day(a.get("valid_from"), "valid_from")
    return a


@_w
async def _p_share(ctx, person, a):
    who = "an ERI person: they must accept before it counts" if a.get("person") and a["person"] != person else "your own share" if a.get("person") else "an external holder you assert: they are not asked"
    return await _prep(ctx, person, a["item"], "Record a share for " + who + ".")


@_w
async def _x_share(ctx, person, a):
    await _fresh(ctx, person, a["item"], a)
    t = today(ctx)
    pct_, units = _share_args(a)
    sid = _det("sh", a["item"], a.get("person") or a.get("holder") or a.get("label"), a.get("percent"), a.get("units"), a.get("valid_from") or t, a.get("rev") or "")
    await (await _s(ctx)).mutate(person, a["item"], lambda b: machine.propose(
        b, person, t, M.day(a.get("valid_from"), "valid_from") or t, person=(str(a["person"]).strip().lower() if a.get("person") else None),
        holder=str(a.get("holder") or ""), label=a.get("label"), percent=pct_, units=units, share_id=sid))
    return "Share recorded."


def _v_respond(a):
    a = _only(a, {"item", "share", "accept"}, {"item", "share"})
    _id(a["item"], "item")
    _id(a["share"], "share")
    if not isinstance(a.get("accept"), bool):
        raise ValueError("accept is true or false")
    return a


@_w
async def _p_respond(ctx, person, a):
    b = await (await _s(ctx)).bundle(person, a["item"])
    if b is None or not any(x.id == a["share"] and x.person == person for x in b.shares):
        raise OpError(machine.NOT_FOUND)
    return Prepared(rev=await (await _s(ctx)).rev(person, a["item"]), preview="Accept or decline a share somebody proposed to you." )


@_w
async def _x_respond(ctx, person, a):
    await _fresh(ctx, person, a["item"], a)
    t = today(ctx)
    await (await _s(ctx)).mutate(person, a["item"], lambda b: machine.respond(b, person, a["share"], a["accept"], t))
    return "Share accepted." if a["accept"] else "Share declined."


def _v_revoke(a):
    a = _only(a, {"item", "share"}, {"item", "share"})
    _id(a["item"], "item")
    _id(a["share"], "share")
    return a


@_w
async def _p_revoke(ctx, person, a):
    return await _prep(ctx, person, a["item"], "End a share (yours, or one you recorded). The history is kept.")


@_w
async def _x_revoke(ctx, person, a):
    t = today(ctx)
    await (await _s(ctx)).mutate(person, a["item"], lambda b: machine.revoke(b, person, a["share"], t))
    return "Share ended."


def _v_vis(a):
    a = _only(a, {"item", "share", "visibility"}, {"item", "share", "visibility"})
    _id(a["item"], "item")
    _id(a["share"], "share")
    if a["visibility"] not in ("own", "all"):
        raise ValueError("visibility: own | all")
    return a


@_w
async def _p_vis(ctx, person, a):
    return await _prep(ctx, person, a["item"], "Choose whether a holder sees the other holders of the item.")


@_w
async def _x_vis(ctx, person, a):
    await _fresh(ctx, person, a["item"], a)
    t = today(ctx)
    await (await _s(ctx)).mutate(person, a["item"], lambda b: machine.set_visibility(b, person, a["share"], a["visibility"], t))
    return "Visibility changed."


def _v_link(a):
    a = _only(a, {"item", "share", "ref_kind", "ref_id"}, {"item", "share"})
    _id(a["item"], "item")
    _id(a["share"], "share")
    if (a.get("ref_kind") or "") not in REFS + ("",):
        raise ValueError("ref_kind: asset | account")
    return a


@_w
async def _p_link(ctx, person, a):
    return await _prep(ctx, person, a["item"], "Say which line of your own books carries the whole item, so your net worth counts only your share.")


@_w
async def _x_link(ctx, person, a):
    await _fresh(ctx, person, a["item"], a)
    t = today(ctx)
    s = await _s(ctx)
    kind, rid = str(a.get("ref_kind") or ""), str(a.get("ref_id") or "")
    taken = bool(kind) and await s.ref_taken(person, kind, rid, a["share"])
    await s.mutate(person, a["item"], lambda b: machine.link_local(b, person, a["share"], kind, rid, t, taken))
    return "Link saved."


# ── rule, flow, freeze ──────────────────────────────────────────────────────

def _v_rule(a):
    a = _only(a, {"item", "valid_from", "parts"}, {"item", "valid_from", "parts"})
    _id(a["item"], "item")
    M.day(a["valid_from"], "valid_from", allow_none=False)
    if not isinstance(a["parts"], list) or not 0 < len(a["parts"]) <= 20:
        raise ValueError("parts is a list of holder and percent")
    for p in a["parts"]:
        if not isinstance(p, dict) or set(p) != {"holder", "percent"}:
            raise ValueError("a part is a holder and a percent")
        calc.percent_of(p["percent"])
    return a


@_w
async def _p_rule(ctx, person, a):
    return await _prep(ctx, person, a["item"], "Split the repayments and costs of an item in a way that is not the share.")


@_w
async def _x_rule(ctx, person, a):
    await _fresh(ctx, person, a["item"], a)
    t = today(ctx)
    parts = {str(p["holder"]): calc.percent_of(p["percent"]) for p in a["parts"]}
    if len(parts) != len(a["parts"]):
        raise ValueError("a holder twice")
    await (await _s(ctx)).mutate(person, a["item"], lambda b: machine.set_rule(b, person, M.day(a["valid_from"], "valid_from", False), parts, t))
    return "Rule saved."


def _v_flow(a):
    a = _only(a, {"item", "on_date", "kind", "amount", "id"}, {"item", "kind", "amount"})
    _id(a["item"], "item")
    if a["kind"] not in FLOW_KINDS:
        raise ValueError("kind: " + " | ".join(FLOW_KINDS))
    if calc.cents_of(a["amount"]) <= 0:
        raise ValueError("amount: more than zero")
    M.day(a.get("on_date"), "on_date")
    if a.get("id"):
        _id(a["id"], "id")
    return a


@_w
async def _p_flow(ctx, person, a):
    return await _prep(ctx, person, a["item"], "Record a repayment, interest, cost or income of a shared item and split it among the holders.")


@_w
async def _x_flow(ctx, person, a):
    t = today(ctx)
    d, c = M.day(a.get("on_date"), "on_date") or t, calc.cents_of(a["amount"])
    fid = a.get("id") or machine.flow_id_for(a["item"], d, a["kind"], c, str(a.get("rev") or ""))
    await (await _s(ctx)).mutate(person, a["item"], lambda b: machine.add_flow(b, person, fid, d, a["kind"], c, t))
    return "Movement recorded."


def _v_freeze(a):
    a = _only(a, {"item", "reason"}, {"item", "reason"})
    _id(a["item"], "item")
    if a["reason"] not in ("dispute", "deceased"):
        raise ValueError("reason: dispute | deceased")
    return a


@_w
async def _p_freeze(ctx, person, a):
    return await _prep(ctx, person, a["item"], "Freeze a shared item: nothing can be written to it until it is unfrozen.")


@_w
async def _x_freeze(ctx, person, a):
    t = today(ctx)
    await (await _s(ctx)).mutate(person, a["item"], lambda b: machine.freeze(b, person, a["reason"], t))
    return "Item frozen."


def _v_unfreeze(a):
    a = _only(a, {"item"}, {"item"})
    _id(a["item"], "item")
    return a


@_w
async def _p_unfreeze(ctx, person, a):
    return await _prep(ctx, person, a["item"], "Unfreeze a shared item.")


@_w
async def _x_unfreeze(ctx, person, a):
    t = today(ctx)
    await (await _s(ctx)).mutate(person, a["item"], lambda b: machine.unfreeze(b, person, t))
    return "Item unfrozen."


_ALL = [Op("shared_item_create", _val(_v_item), _p_item, _x_item), Op("shared_value_set", _val(_v_value), _p_value, _x_value),
        Op("shared_share_set", _val(_v_share), _p_share, _x_share), Op("shared_share_respond", _val(_v_respond), _p_respond, _x_respond),
        Op("shared_share_revoke", _val(_v_revoke), _p_revoke, _x_revoke), Op("shared_share_visibility", _val(_v_vis), _p_vis, _x_vis),
        Op("shared_share_link", _val(_v_link), _p_link, _x_link), Op("shared_rule_set", _val(_v_rule), _p_rule, _x_rule),
        Op("shared_flow_add", _val(_v_flow), _p_flow, _x_flow), Op("shared_freeze", _val(_v_freeze), _p_freeze, _x_freeze),
        Op("shared_unfreeze", _val(_v_unfreeze), _p_unfreeze, _x_unfreeze), Op("shared_value_propose", _val(_v_vprop), _p_vprop, _x_vprop),
        Op("shared_value_respond", _val(_v_vresp), _p_vresp, _x_vresp), Op("shared_share_request", _val(_v_request), _p_request, _x_request)]
SHARE_OPS: Dict[str, Op] = {o.name: o for o in _ALL}
# what the AGENT may propose as a card. Consent (respond, revoke), visibility, freezing and shares are the person's own screens.
AGENT_OPS = ("shared_item_create", "shared_value_set", "shared_flow_add")
CARD_TEXT = {
    "shared_item_create": "Add an item you share with somebody.", "shared_value_set": "Change the total of a shared item.",
    "shared_share_set": "Change a share of a shared item.", "shared_share_respond": "Answer a proposed share.", "shared_share_revoke": "End a share.",
    "shared_share_visibility": "Change who sees the holders of a shared item.", "shared_share_link": "Link a shared item to a line of your books.",
    "shared_rule_set": "Change how a shared item's movements are split.", "shared_flow_add": "Add a movement of a shared item.",
    "shared_value_propose": "Propose a new total for a shared item.", "shared_value_respond": "Answer a proposed total.",
    "shared_share_request": "Propose a change of your own share.", "shared_freeze": "Freeze a shared item.", "shared_unfreeze": "Unfreeze a shared item.",
}
assert set(CARD_TEXT) == set(SHARE_OPS)
