# SPDX-License-Identifier: MPL-2.0
"""The approved writes of ERI Fiscale, on the `Op` shape of the plan layer (`plan/opsbase.py`): `validate`, `prepare` (revision and a preview), `execute`
(idempotent, a moved revision is `StaleRequest`). Messages are generic sentences: never an amount, a kind or a reference (a card travels in a push).

**Only a person confirms.** `AGENT_OPS` is the whole list of what an agent card may do: it can PROPOSE a declared item and nothing else. Confirming, adding,
dismissing, reopening or removing an item, and every override, are NOT in it, and `execute` refuses them again when the actor is not the person (the route also
answers 403 to a card). A proposal counts for nothing in any number until a person confirms it. Nothing is filed anywhere."""
from __future__ import annotations

import copy
import os
from datetime import date
from typing import Any, Dict, Optional

from ..native.store import StoreError
from ..plan.opsbase import Ctx, Op, OpError, Prepared, StaleRequest
from . import agentpacks, model as M, packs
from .model import FLAT_KEY, Income, Item, Override, Payment, Profile, TaxError


def _w(fn):
    async def run(*a, **k):
        try:
            return await fn(*a, **k)
        except (TaxError, StoreError) as e:
            raise OpError(str(e)[:120] if isinstance(e, TaxError) else "the tax store is not available") from None
    return run


def _v(fn):
    def run(a):
        try:
            return fn(dict(a))
        except TaxError as e:
            raise OpError(str(e)[:120]) from None
    return run


async def _s(ctx: Ctx):
    return await ctx.get("tax")


def _today(ctx: Ctx) -> date:
    t = getattr(ctx, "today", None)
    return t() if callable(t) else (t or date.today())


def _person_only(ctx: Ctx) -> None:
    if ctx.actor != "person":
        raise OpError("only you can do this, on your own screen")


async def _audit(ctx: Ctx, person: str, action: str) -> None:
    try:
        await (await ctx.get("settings")).audit(ctx.actor, person, action)
    except Exception:  # noqa: BLE001 - an audit that cannot be written never undoes the write; nothing is logged with a value
        pass


# ── the profile ───────────────────────────────────────────────────────────────────────────────────────────────

@_w
async def p_profile(ctx, person, a):
    return Prepared(await (await _s(ctx)).rev(person, "profile", ""), "Save your tax country and household. They are inputs to an estimate, not advice, and stay private to you.")


@_w
async def e_profile(ctx, person, a):
    _person_only(ctx)
    st = await _s(ctx)
    if a.get("rev") and a["rev"] != await st.rev(person, "profile", ""):
        raise StaleRequest("the tax profile changed since the request")
    if a.get("partner") == person:
        raise OpError("the partner is another person")
    await st.set_profile(Profile(person=person, **{k: a.get(k, "") for k in ("country", "filing_mode", "situation", "members", "region", "municipality", "zone", "partner")}))
    await _audit(ctx, person, "tax_profile_set")
    return "Saved."


# ── incomes and payments (what the estimate starts from) ────────────────────────────────────────────────────────

@_w
async def p_income(ctx, person, a):
    return Prepared("new", "Record an income of the year with the tax already withheld on it. It is an input to the estimate; nothing is filed.")


@_w
async def e_income(ctx, person, a):
    _person_only(ctx)
    await (await _s(ctx)).put_income(person, Income(**{k: a[k] for k in ("id", "tax_year", "kind", "gross_cents", "gross_low_cents", "gross_high_cents", "costs_cents", "withheld_cents", "regime")}))
    await _audit(ctx, person, "tax_income_set")
    return "Saved."


def _v_drop(a):
    if set(a) - {"id"}:
        raise TaxError("unknown fields")
    return {"id": M.opaque(a.get("id"), "id", True)}


@_w
async def p_drop(ctx, person, a):
    return Prepared("any", "Remove this entry from your tax inputs.")


@_w
async def e_income_drop(ctx, person, a):
    _person_only(ctx)
    n = await (await _s(ctx)).drop_income(person, a["id"])
    await _audit(ctx, person, "tax_income_clear")
    return "Removed." if n else "Already removed: nothing changed."


@_w
async def p_payment(ctx, person, a):
    return Prepared("new", "Record a tax payment or refund. It lowers or raises the balance of the estimate; nothing is paid or filed from here.")


@_w
async def e_payment(ctx, person, a):
    _person_only(ctx)
    await (await _s(ctx)).put_payment(person, Payment(a["id"], a["tax_year"], date.fromisoformat(a["paid_on"]), a["kind"], a["cents"]))
    await _audit(ctx, person, "tax_payment_add")
    return "Saved."


@_w
async def e_payment_drop(ctx, person, a):
    _person_only(ctx)
    n = await (await _s(ctx)).drop_payment(person, a["id"])
    await _audit(ctx, person, "tax_payment_clear")
    return "Removed." if n else "Already removed: nothing changed."


# ── declared items: an agent proposes, a person confirms ────────────────────────────────────────────────────────

def _new_item(ctx: Ctx, a: Dict[str, Any], state: str, person: str) -> Item:
    on = _today(ctx)
    return Item(a["id"], a["tax_year"], a["kind"], a["base_cents"], date.fromisoformat(a["paid_on"]), state, "agent" if ctx.actor == "agent_card" else "person",
                a["rule_ref"], a["pack_version"], a["pack_as_of"], a["evidence_ref"], a["source_ref"], person if state == "confirmed" else "", on if state == "confirmed" else None)


async def _from_catalogue(ctx: Ctx, person: str, a: Dict[str, Any]) -> Dict[str, Any]:
    """An agent card proposes only what the person's country catalogue lists: `rule_ref` is one of its entries, the kind is that entry's, and the catalogue's version and
    date are written here, not taken from the card. A person adding an item on their own screen is not held to the catalogue."""
    if ctx.actor != "agent_card":
        return a
    profile = await (await _s(ctx)).profile(person)
    if profile is None:
        raise OpError("tell ERI your tax country first")
    doc = agentpacks.load(profile.country, a["tax_year"], os.environ)
    if doc is None:
        raise OpError("there is no tax-agent catalogue for this country and year")
    e = agentpacks.entry(doc, a["rule_ref"]) if a["rule_ref"] else None
    if e is None:
        raise OpError("an agent proposes only what the catalogue lists: give its entry as rule_ref")
    if a["kind"] != e["kind"]:
        raise OpError("the kind does not match the catalogue entry")
    return {**a, "pack_version": doc["version"], "pack_as_of": doc["as_of"]}


@_w
async def p_propose(ctx, person, a):
    await _from_catalogue(ctx, person, a)
    return Prepared(await (await _s(ctx)).rev(person, "item", a["id"]),
                    "Add a possible deduction or credit to your list to look at. It counts for nothing until you confirm it yourself, and nothing is filed.")


@_w
async def e_propose(ctx, person, a):
    a = await _from_catalogue(ctx, person, a)
    st = await _s(ctx)
    have = await st.item(person, a["id"])
    if have is not None:
        return "Already on your list: nothing changed."          # a confirmed item stays confirmed, a «not now» stays remembered: a proposal never resurrects either
    await st.put_item(person, _new_item(ctx, a, "proposed", person))
    await _audit(ctx, person, "tax_item_propose")
    return "Added to your list as a proposal. It counts for nothing until you confirm it."


@_w
async def p_add(ctx, person, a):
    return Prepared("new", "Add this deduction or credit as confirmed by you: it will count in your estimate.")


@_w
async def e_add(ctx, person, a):
    _person_only(ctx)
    st = await _s(ctx)
    have = await st.item(person, a["id"])
    if have is not None and have.state == "confirmed":
        return "Already confirmed: nothing changed."
    await st.put_item(person, _new_item(ctx, a, "confirmed", person))
    await _audit(ctx, person, "tax_item_add")
    return "Added and confirmed: it counts in your estimate."


def _v_id(a):
    if set(a) - {"id", "evidence_ref"}:
        raise TaxError("unknown fields")
    return {"id": M.opaque(a.get("id"), "id", True), "evidence_ref": M.opaque(a.get("evidence_ref"), "evidence_ref")}


async def _get(ctx: Ctx, person: str, a: Dict[str, Any]) -> Item:
    it = await (await _s(ctx)).item(person, a["id"])
    if it is None:
        raise OpError("that item is not on your list")
    return it


@_w
async def p_confirm(ctx, person, a):
    it = await _get(ctx, person, a)
    if it.state == "confirmed":
        return Prepared(await (await _s(ctx)).rev(person, "item", a["id"]), "Already confirmed: nothing to change.")
    if it.state != "proposed":
        raise OpError("reopen it first: it was set aside")
    warn = "" if (it.evidence_ref or a.get("evidence_ref")) else " It has no evidence document linked yet; you can add one."
    return Prepared(await (await _s(ctx)).rev(person, "item", a["id"]), "Confirm this deduction or credit: it will count in your estimate, with you as the person who confirmed it." + warn)


@_w
async def e_confirm(ctx, person, a):
    _person_only(ctx)                                   # the one door to `confirmed`: the person, on their own screen
    st = await _s(ctx)
    it = await _get(ctx, person, a)
    if it.state == "confirmed":
        return "Already confirmed: nothing changed."
    if a.get("rev") and a["rev"] != await st.rev(person, "item", a["id"]):
        raise StaleRequest("the item changed since the request")
    if it.state != "proposed":
        raise OpError("reopen it first: it was set aside")
    await st.put_item(person, Item(**{**it.__dict__, "state": "confirmed", "confirmed_by": person, "confirmed_on": _today(ctx), "evidence_ref": a.get("evidence_ref") or it.evidence_ref}))
    await _audit(ctx, person, "tax_item_confirm")
    return "Confirmed: it counts in your estimate."


@_w
async def p_dismiss(ctx, person, a):
    it = await _get(ctx, person, a)
    return Prepared(await (await _s(ctx)).rev(person, "item", a["id"]), "Set this aside for now. It is remembered and you can reopen it." if it.state != "confirmed" else "Set this confirmed item aside: it stops counting.")


@_w
async def e_dismiss(ctx, person, a):
    _person_only(ctx)
    st = await _s(ctx)
    it = await _get(ctx, person, a)
    if it.state == "dismissed":
        return "Already set aside: nothing changed."
    await st.put_item(person, Item(**{**it.__dict__, "state": "dismissed", "confirmed_by": "", "confirmed_on": None}))
    await _audit(ctx, person, "tax_item_dismiss")
    return "Set aside. You can reopen it."


@_w
async def p_reopen(ctx, person, a):
    await _get(ctx, person, a)
    return Prepared(await (await _s(ctx)).rev(person, "item", a["id"]), "Put this item back on your list as a proposal.")


@_w
async def e_reopen(ctx, person, a):
    _person_only(ctx)
    st = await _s(ctx)
    it = await _get(ctx, person, a)
    if it.state == "proposed":
        return "Already on your list: nothing changed."
    await st.put_item(person, Item(**{**it.__dict__, "state": "proposed", "confirmed_by": "", "confirmed_on": None}))
    await _audit(ctx, person, "tax_item_reopen")
    return "Back on your list as a proposal."


@_w
async def p_remove(ctx, person, a):
    await _get(ctx, person, a)
    return Prepared(await (await _s(ctx)).rev(person, "item", a["id"]), "Remove this item from your list.")


@_w
async def e_remove(ctx, person, a):
    _person_only(ctx)
    n = await (await _s(ctx)).drop_item(person, a["id"])
    await _audit(ctx, person, "tax_item_remove")
    return "Removed." if n else "Already removed: nothing changed."


# ── the override layer ───────────────────────────────────────────────────────────────────────────────────────────

@_w
async def p_override(ctx, person, a):
    shipped = packs.shipped(a["country"], a["tax_year"], os.environ)
    if not shipped:
        raise OpError("this country and year have no shipped pack: write a flat-tax set instead")
    probe = copy.deepcopy(shipped[-1])
    rule = next((r for r in probe.get("rules", []) if r.get("id") == a["rule"]), None)
    if rule is None or not packs._set(rule["rule"], a["field"], a["value"]):
        raise OpError("that rule or number is not in the pack: only a number that is already there can be changed")
    return Prepared(await (await _s(ctx)).rev(person, "override", f"{a['country']}{a['tax_year']}{a['rule']}{a['field']}"),
                    "Use your own number for this rule. Your estimate will then use your whole set, labelled custom, unverified; the shipped pack is not touched.")


@_w
async def e_override(ctx, person, a):
    _person_only(ctx)
    await (await _s(ctx)).put_override(person, Override(a["country"], a["tax_year"], a["rule"], a["field"], a["value"]))
    await _audit(ctx, person, "tax_override_set")
    return "Saved: your estimate uses your own number, labelled custom, unverified."


def _v_override_clear(a):
    if set(a) - {"country", "tax_year", "rule", "field"}:
        raise TaxError("unknown fields")
    field_ = a.get("field")
    if field_ is not None and (not isinstance(field_, str) or not M.FIELD_PATH.match(field_)):
        raise TaxError("field is the name of a number of the rule")
    return {"country": M.country_of(a.get("country")), "tax_year": M.year_of(a.get("tax_year")), "rule": M.ident(a["rule"], "rule") if a.get("rule") else None, "field": field_}


@_w
async def p_override_clear(ctx, person, a):
    return Prepared("any", "Go back to the shipped numbers for this rule (or for the whole country and year if you name no rule).")


@_w
async def e_override_clear(ctx, person, a):
    _person_only(ctx)
    n = await (await _s(ctx)).drop_overrides(person, a["country"], a["tax_year"], a.get("rule"), a.get("field"))
    await _audit(ctx, person, "tax_override_clear")
    return "Back to the shipped numbers." if n else "Nothing to clear."


@_w
async def p_flat(ctx, person, a):
    if packs.shipped(a["country"], a["tax_year"], os.environ):
        raise OpError("this country has a shipped pack: change its rules with an override instead")
    return Prepared("new", "Write your own flat rate and allowance for this country and year. The estimate is labelled custom, unverified.")


@_w
async def e_flat(ctx, person, a):
    _person_only(ctx)
    if packs.shipped(a["country"], a["tax_year"], os.environ):
        raise OpError("this country has a shipped pack: change its rules with an override instead")
    st = await _s(ctx)
    await st.drop_overrides(person, a["country"], a["tax_year"], FLAT_KEY)
    for f, v in (("rate_bp", a["rate_bp"]), ("allowance_cents", a["allowance_cents"])):
        await st.put_override(person, Override(a["country"], a["tax_year"], FLAT_KEY, f, v, a["currency"]))
    await _audit(ctx, person, "tax_custom_flat_set")
    return "Saved: a custom flat-tax set, labelled custom, unverified."


def _v_flat(a):
    return M.clean_flat(a)


TAX_OPS: Dict[str, Op] = {o.name: o for o in (
    Op("tax_profile_set", _v(M.clean_profile), p_profile, e_profile),
    Op("tax_income_set", _v(M.clean_income), p_income, e_income),
    Op("tax_income_clear", _v(_v_drop), p_drop, e_income_drop),
    Op("tax_payment_add", _v(M.clean_payment), p_payment, e_payment),
    Op("tax_payment_clear", _v(_v_drop), p_drop, e_payment_drop),
    Op("tax_item_propose", _v(M.clean_item), p_propose, e_propose),
    Op("tax_item_add", _v(M.clean_item), p_add, e_add),
    Op("tax_item_confirm", _v(_v_id), p_confirm, e_confirm),
    Op("tax_item_dismiss", _v(_v_id), p_dismiss, e_dismiss),
    Op("tax_item_reopen", _v(_v_id), p_reopen, e_reopen),
    Op("tax_item_remove", _v(_v_id), p_remove, e_remove),
    Op("tax_override_set", _v(M.clean_override), p_override, e_override),
    Op("tax_override_clear", _v(_v_override_clear), p_override_clear, e_override_clear),
    Op("tax_custom_flat_set", _v(_v_flat), p_flat, e_flat),
)}

AGENT_OPS = ("tax_item_propose",)                      # the ONLY thing an agent card may do: propose

CARD_TEXT = {
    "tax_profile_set": "Save your tax country and household.", "tax_income_set": "Record an income of the year.", "tax_income_clear": "Remove an income entry.",
    "tax_payment_add": "Record a tax payment or refund.", "tax_payment_clear": "Remove a payment entry.", "tax_item_propose": "A possible deduction or credit to look at.",
    "tax_item_add": "Add a deduction or credit you confirm.", "tax_item_confirm": "Confirm a proposed deduction or credit.", "tax_item_dismiss": "Set a proposal aside.",
    "tax_item_reopen": "Put an item back on your list.", "tax_item_remove": "Remove an item.", "tax_override_set": "Use your own number for a rule.",
    "tax_override_clear": "Go back to the shipped numbers.", "tax_custom_flat_set": "Write your own flat-tax set.",
}
assert set(CARD_TEXT) == set(TAX_OPS) and set(AGENT_OPS) <= set(TAX_OPS)
