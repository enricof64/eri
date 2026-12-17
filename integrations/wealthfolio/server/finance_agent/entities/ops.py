# SPDX-License-Identifier: MPL-2.0
"""The approved writes of participations and companies (SPEC 926.4), on the same `Op` shape as the assets layer (`plan/opsbase.py`): `prepare`
validates, freezes the revision and returns a safe preview; `execute` re-reads it and raises `StaleRequest` when it moved. Every op is idempotent.

Messages are STABLE CODES or generic sentences: never a name, a label, a percentage or an amount in an error (SPEC 926.3). The card text is one
generic sentence per operation (the body travels in the push, and 926.3 keeps names, percentages and amounts out of every push)."""
from __future__ import annotations

import hashlib
from datetime import date
from typing import Any, Dict, List, Optional

from ..assets import model as M
from ..assets import ops_assets as OA
from ..assets.ops_assets import MAX_BATCH, _check_rev, _only, _rec, _val, _wrap, today
from ..native.store import StoreError
from ..plan.opsbase import Ctx, Op, OpError, Prepared, StaleRequest
from . import calc, model as E
from .store import FORBIDDEN, NOT_FOUND, REGISTER_INVALID, STAKE_INVALID, EntityStore

NOT_FOUND_MSG = NOT_FOUND


def _w(fn):
    """`_wrap` that also turns a store's stable code into the OpError text unchanged."""
    return _wrap(fn)


async def _es(ctx: Ctx) -> EntityStore:
    return await ctx.get("entities")


async def _entity(ctx: Ctx, person: str, entity_id: str):
    got = await (await _es(ctx)).entity(person, str(entity_id))
    if got is None:
        raise OpError(NOT_FOUND)                      # a non-member and a missing entity are the same
    return got


async def _prep(ctx: Ctx, person: str, entity_id: Optional[str], preview: str) -> Prepared:
    return Prepared(rev=await (await _es(ctx)).rev(person, entity_id) if entity_id else "new", preview=preview)


async def _check_ent_rev(ctx: Ctx, person: str, entity_id: str, a: Dict[str, Any]) -> None:
    if a.get("rev") and a["rev"] != await (await _es(ctx)).rev(person, entity_id):
        raise StaleRequest("the entity changed since the request")


def _det_id(prefix: str, *parts: str) -> str:
    return prefix + "_" + hashlib.sha1("|".join(parts).encode()).hexdigest()[:12]


def _frozen(a: Dict[str, Any], prefix: str) -> Optional[str]:
    rid = str(a.get("rev") or "")
    return rid[4:] if rid.startswith("new:") and M.ID.match(rid[4:]) and rid[4:].startswith(prefix + "_") else None


# ── entities ────────────────────────────────────────────────────────────────

CREATE = {"name", "kind", "currency", "equity", "equity_as_of", "register"}


def _v_create(a):
    a = _only(a, CREATE, {"name", "currency"})
    M.text(a["name"], "name", 120)
    if a.get("kind", "company") not in E.KINDS:
        raise OpError("kind: " + " | ".join(E.KINDS))
    M.currency(a["currency"])
    if a.get("equity") not in (None, ""):
        _equity(a["equity"])
    M.day(a.get("equity_as_of"), "equity_as_of")
    rows = [E.clean_register_row(r) for r in (a.get("register") or [])]
    if len(rows) > 50:
        raise OpError("the register has at most 50 rows")
    if not calc.register_ok([r["percent"] for r in rows if not r["remove"]]):
        raise OpError(REGISTER_INVALID)
    return a


def _equity(v: Any) -> float:
    """The declared net equity: a deficit is allowed (a negative number), the asset floor is applied when it is used."""
    try:
        x = float(str(v).replace(",", "."))
    except ValueError:
        raise ValueError("equity is not a number") from None
    if x != x or abs(x) > 1e12:
        raise ValueError("equity is out of range")
    return round(x, 2)


@_w
async def _p_create(ctx, person, a):
    return Prepared(rev="new:" + E.new_id("ent"), preview="Add a company or other entity" + (" with a register of " + str(len(a.get("register") or [])) + " row(s)." if a.get("register") else "."))


@_w
async def _x_create(ctx, person, a):
    s = await _es(ctx)
    eid = _frozen(a, "ent") or E.new_id("ent")
    if any(e.id == eid for e, _ in await s.entities(person)):
        return "That entity was already added."
    rec = E.EntityRec(eid, M.text(a["name"], "name", 120), a.get("kind", "company"), M.currency(a["currency"]), person, "active",
                      _equity(a["equity"]) if a.get("equity") not in (None, "") else None, M.day(a.get("equity_as_of"), "equity_as_of"))
    await s.create_entity(person, rec)
    for i, raw in enumerate(a.get("register") or []):
        await _put_row(ctx, person, eid, E.clean_register_row(raw), i)
    return "Entity added."


def _v_update(a):
    a = _only(a, {"entity", "name", "status", "equity", "equity_as_of"}, {"entity"})
    if "name" in a:
        M.text(a["name"], "name", 120)
    if a.get("status") not in (None, "") and a["status"] not in E.STATUSES:
        raise OpError("status: " + " | ".join(E.STATUSES))
    if a.get("equity") not in (None, ""):
        _equity(a["equity"])
    M.day(a.get("equity_as_of"), "equity_as_of")
    return a


@_w
async def _p_update(ctx, person, a):
    got = await _entity(ctx, person, a["entity"])
    if got[1].role != "owner":
        raise OpError(FORBIDDEN)
    return await _prep(ctx, person, got[0].id, "Change the details of an entity.")


@_w
async def _x_update(ctx, person, a):
    rec, m = await _entity(ctx, person, a["entity"])
    if m.role != "owner":
        raise OpError(FORBIDDEN)
    await _check_ent_rev(ctx, person, rec.id, a)
    if "name" in a:
        rec.name = M.text(a["name"], "name", 120)
    if a.get("status"):
        rec.status = a["status"]
    if "equity" in a:
        rec.equity = _equity(a["equity"]) if a["equity"] not in (None, "") else None
    if "equity_as_of" in a:
        rec.equity_as_of = M.day(a["equity_as_of"], "equity_as_of")
    await (await _es(ctx)).update_entity(person, rec)
    return "Entity updated."


def _v_delete(a):
    return _only(a, {"entity"}, {"entity"})


@_w
async def _p_delete(ctx, person, a):
    got = await _entity(ctx, person, a["entity"])
    return await _prep(ctx, person, got[0].id, "Remove an entity with its register and its members. Your stakes keep their own data.")


@_w
async def _x_delete(ctx, person, a):
    rec, m = await _entity(ctx, person, a["entity"])
    if m.role != "owner":
        raise OpError(FORBIDDEN)
    await _check_ent_rev(ctx, person, rec.id, a)
    await (await _es(ctx)).delete_entity(person, rec.id)
    return "Entity removed."


# ── members: invitation and acceptance (A5) ─────────────────────────────────

def _v_invite(a):
    a = _only(a, {"entity", "person"}, {"entity", "person"})
    M.text(a["person"], "person", 64)
    return a


@_w
async def _p_invite(ctx, person, a):
    got = await _entity(ctx, person, a["entity"])
    if got[1].role != "owner":
        raise OpError(FORBIDDEN)
    return await _prep(ctx, person, got[0].id, "Invite an ERI person to see the register and hold their own stake.")


@_w
async def _x_invite(ctx, person, a):
    rec, m = await _entity(ctx, person, a["entity"])
    if m.role != "owner":
        raise OpError(FORBIDDEN)
    await (await _es(ctx)).invite(person, rec.id, str(a["person"]).strip().lower())
    return "Invitation sent."


def _v_accept(a):
    return _only(a, {"entity"}, {"entity"})


@_w
async def _p_accept(ctx, person, a):
    got = next(((e, m) for e, m in await (await _es(ctx)).entities(person) if e.id == str(a["entity"]) and not m.accepted), None)
    if got is None:
        raise OpError(NOT_FOUND)
    return Prepared(rev="invite", preview="Accept the invitation: you will see the register and can add your own row.")


@_w
async def _x_accept(ctx, person, a):
    s = await _es(ctx)
    if await s.accept(person, str(a["entity"])):
        return "Invitation accepted."
    if await s.entity(person, str(a["entity"])) is not None:
        return "You already belong to that entity."                  # idempotent
    raise OpError(NOT_FOUND)


def _v_leave(a):
    a = _only(a, {"entity", "person"}, {"entity"})
    return a


@_w
async def _p_leave(ctx, person, a):
    who = str(a.get("person") or person).strip().lower()
    s = await _es(ctx)
    if not any(e.id == str(a["entity"]) for e, _ in await s.entities(person)):
        raise OpError(NOT_FOUND)
    return Prepared(rev=await s.rev(person, str(a["entity"])) if await s.entity(person, str(a["entity"])) else "none",
                    preview="Leave the entity (your register row goes with you)." if who == person else "Remove a member or an invitation.")


@_w
async def _x_leave(ctx, person, a):
    who = str(a.get("person") or person).strip().lower()
    if not await (await _es(ctx)).remove_member(person, str(a["entity"]), who):
        return "Nothing to remove."                                  # idempotent
    return "Member removed."


# ── the register ────────────────────────────────────────────────────────────

SH_KEYS = {"entity", "holder", "person", "label", "percent", "units", "unit_nominal", "as_of", "note", "shareholder_id", "remove"}


def _v_shareholder(a):
    a = _only(a, SH_KEYS, {"entity", "holder"})
    E.clean_register_row({k: v for k, v in a.items() if k != "entity"})
    return a


async def _put_row(ctx: Ctx, person: str, eid: str, row: Dict[str, Any], idx: int, frozen: Optional[str] = None) -> str:
    s = await _es(ctx)
    cur = await s.register(person, eid)
    if row["kind"] == "eri_member":
        row = {**row, "person": row.get("person") or person}
    if row["kind"] == "eri_member" and row.get("person") != person:
        raise OpError(FORBIDDEN)                                      # each ERI member edits only their own row
    # an ERI member's row has one id for life; any other row is a NEW holder unless it names its id (a card freezes the new one in its revision, a
    # direct edit mints one): two unlabeled holders must never overwrite each other
    sid = row.get("id") or (_det_id("shr", eid, row["kind"], row.get("person") or "") if row["kind"] == "eri_member" else frozen or E.new_id("shr"))
    if row["remove"]:
        return "Row removed." if await s.delete_shareholder(person, eid, sid) else "Nothing to remove."
    got = next((r for r in cur if r.id == sid), None)
    sh = E.Shareholder(sid, eid, row["kind"], row["percent"], row.get("as_of") or date.today(), row.get("person"), row.get("label"), row.get("units"),
                       row.get("unit_nominal"), row.get("note"))
    if got is not None and got.kind != sh.kind:
        raise OpError(FORBIDDEN)
    await s.set_shareholder(person, sh)
    return "Register updated."


@_w
async def _p_shareholder(ctx, person, a):
    rec, m = await _entity(ctx, person, a["entity"])
    row = E.clean_register_row({k: v for k, v in a.items() if k not in ("entity", "rev")})
    if row["kind"] == "eri_member":
        row["person"] = row.get("person") or person
    if row["kind"] == "eri_member" and row.get("person") != person:
        raise OpError(FORBIDDEN)
    if row["kind"] != "eri_member" and m.role != "owner":
        raise OpError(FORBIDDEN)
    if not row["remove"]:
        target = _det_id("shr", rec.id, "eri_member", row.get("person") or "") if row["kind"] == "eri_member" else row.get("id")
        others = [r.percent for r in await (await _es(ctx)).register(person, rec.id) if r.id != target]
        if not calc.register_ok(others + [row["percent"]]):
            raise OpError(REGISTER_INVALID)
    p = await _prep(ctx, person, rec.id, ("Remove" if row["remove"] else "Set") + " one row of the register.")
    return Prepared(rev=p.rev if row["kind"] == "eri_member" or row.get("id") else p.rev + ":new:" + E.new_id("shr"), preview=p.preview)


@_w
async def _x_shareholder(ctx, person, a):
    rec, m = await _entity(ctx, person, a["entity"])
    rev = str(a.get("rev") or "")
    frozen = None
    if ":new:" in rev:
        rev, frozen = rev.split(":new:", 1)
        a = {**a, "rev": rev}
        if any(r.id == frozen for r in await (await _es(ctx)).register(person, rec.id)):
            return "That row was already added."                         # idempotent: the same frozen card twice adds nothing
    await _check_ent_rev(ctx, person, rec.id, a)
    row = E.clean_register_row({k: v for k, v in a.items() if k not in ("entity", "rev")})
    if row["kind"] != "eri_member" and m.role != "owner":
        raise OpError(FORBIDDEN)
    return await _put_row(ctx, person, rec.id, row, 0, frozen)


# ── stakes ──────────────────────────────────────────────────────────────────

STAKE_KEYS = {"name", "currency", "entity", "entity_name", "stake_percent", "shareholder", "units", "cost_basis", "valuation_method", "value", "value_date",
              "owners", "acquired_on", "notes", "review_interval_days"}


def _v_stake_create(a):
    a = _only(a, STAKE_KEYS, {"name", "currency"})
    M.text(a["name"], "name", 120)
    M.currency(a["currency"])
    if not a.get("entity") and not a.get("entity_name"):
        raise OpError("an entity or an entity_name is required")
    if a.get("entity_name"):
        M.text(a["entity_name"], "entity_name", 120)
    if a.get("stake_percent") not in (None, ""):
        E.pct_any(a["stake_percent"], "stake_percent")
    if a.get("valuation_method", "stake_value") not in E.METHODS:
        raise OpError("valuation_method: " + " | ".join(E.METHODS))
    E.qty(a.get("units"), "units")
    if a.get("cost_basis") not in (None, ""):
        M.money(a["cost_basis"], "cost_basis")
    if a.get("value") not in (None, ""):
        M.money(a["value"], "value")
    M.day(a.get("value_date"), "value_date")
    M.day(a.get("acquired_on"), "acquired_on")
    if a.get("owners"):
        M.clean_owners(a["owners"], "_")
    return a


async def _resolve_link(ctx: Ctx, person: str, a: Dict[str, Any]):
    """`(entity or None, entity_name, shareholder or None, percent or None)` of a stake being created: a linked stake reads its register row."""
    if not a.get("entity"):
        return None, M.text(a["entity_name"], "entity_name", 120), None, (E.pct_any(a["stake_percent"], "stake_percent") if a.get("stake_percent") not in (None, "") else None)
    rec, _m = await _entity(ctx, person, a["entity"])
    reg = await (await _es(ctx)).register(person, rec.id)
    sid = str(a.get("shareholder") or "")
    row = next((r for r in reg if r.id == sid), None) if sid else next((r for r in reg if r.person == person), None)
    if sid and (row is None or row.person != person):
        raise OpError(STAKE_INVALID)
    pct = row.percent if row else (E.pct_any(a["stake_percent"], "stake_percent") if a.get("stake_percent") not in (None, "") else None)
    return rec, rec.name, row, pct


@_w
async def _p_stake_create(ctx, person, a):
    await _resolve_link(ctx, person, a)
    bits = []
    if a.get("value") not in (None, ""):
        bits.append(f"a declared value of {M.money(a['value'], 'value')} {M.currency(a['currency'])}")
    if a.get("cost_basis") not in (None, ""):
        bits.append(f"a cost basis of {M.money(a['cost_basis'], 'cost_basis')}")
    return Prepared(rev="new:" + M.new_id(), preview="Add an equity stake" + (" with " + " and ".join(bits) if bits else "") + ".")


@_w
async def _x_stake_create(ctx, person, a):
    s, es = await ctx.get("assets"), await _es(ctx)
    rid = str(a.get("rev") or "")
    new_id = rid[4:] if rid.startswith("new:") and M.ID.match(rid[4:]) else M.new_id()
    if await s.asset(person, new_id) is not None:
        return "That stake was already added."                        # idempotent
    ent, ent_name, row, pct = await _resolve_link(ctx, person, a)
    owners = M.clean_owners(a.get("owners"), person)
    if person not in {o.person for o in owners}:
        raise OpError("you must be one of the owners")
    scope = "person:" + person if len(owners) == 1 else "joint:" + "+".join(sorted(o.person for o in owners))
    rec = M.AssetRec(id=new_id, scope=scope, person=person, name=M.text(a["name"], "name", 120), category=M.STAKE_CATEGORY, currency=M.currency(a["currency"]),
                     owners=owners, acquired_on=M.day(a.get("acquired_on"), "acquired_on"), notes=M.text(a.get("notes"), "notes", 2000, required=False),
                     review_interval_days=int(a.get("review_interval_days") or 365))
    await s.save_asset(person, rec)
    try:
        await es.put_stake(person, E.StakeRec(rec.id, ent_name, ent.id if ent else None, pct, row.id if row else None, E.qty(a.get("units"), "units"),
                                              M.money(a.get("cost_basis") or 0, "cost_basis") or 0.0, a.get("valuation_method", "stake_value")))
    except StoreError:
        await s.delete_asset(person, rec.id)                          # nothing half-made
        raise
    if a.get("value") not in (None, ""):
        await s.add_valuation(person, M.Valuation(rec.id, M.day(a.get("value_date"), "value_date") or today(ctx), M.money(a["value"], "value"), rec.currency, "manual", "declared", True))
    return "Stake added."


SET_KEYS = {"asset", "amount", "date", "note", "valuation_method", "cost_basis", "stake_percent", "units", "shareholder"}


def _v_stake_set(a):
    a = _only(a, SET_KEYS, {"asset"})
    if not any(a.get(k) not in (None, "") for k in SET_KEYS - {"asset", "date", "note"}):
        raise OpError("nothing to change")
    if a.get("amount") not in (None, ""):
        M.money(a["amount"], "amount")
    M.day(a.get("date"), "date")
    if a.get("valuation_method") not in (None, "") and a["valuation_method"] not in E.METHODS:
        raise OpError("valuation_method: " + " | ".join(E.METHODS))
    if a.get("cost_basis") not in (None, ""):
        M.money(a["cost_basis"], "cost_basis")
    if a.get("stake_percent") not in (None, ""):
        E.pct_any(a["stake_percent"], "stake_percent")
    E.qty(a.get("units"), "units")
    return a


async def _stake_of(ctx: Ctx, person: str, asset: str):
    rec = await _rec(ctx, person, asset)
    st = (await (await _es(ctx)).stakes(person)).get(rec.id)
    if rec.category != M.STAKE_CATEGORY or st is None:
        raise OpError(STAKE_INVALID)
    return rec, st


async def _stake_prep(ctx, person, rec, preview):
    es = await _es(ctx)
    return Prepared(rev=await (await ctx.get("assets")).rev(person, rec.id) + ":" + await es.stake_rev(person, rec.id), preview=preview)


async def _stake_rev_check(ctx, person, rec, a):
    if a.get("rev") and a["rev"] != await (await ctx.get("assets")).rev(person, rec.id) + ":" + await (await _es(ctx)).stake_rev(person, rec.id):
        raise StaleRequest("the stake changed since the request")


@_w
async def _p_stake_set(ctx, person, a):
    rec, _st = await _stake_of(ctx, person, a["asset"])
    bits = []
    if a.get("amount") not in (None, ""):
        bits.append(f"a value of {M.money(a['amount'], 'amount')} {rec.currency} dated {(M.day(a.get('date'), 'date') or today(ctx)).isoformat()}")
    bits += [k.replace("_", " ") for k in ("valuation_method", "cost_basis", "stake_percent", "units", "shareholder") if a.get(k) not in (None, "")]
    return await _stake_prep(ctx, person, rec, "Change " + ", ".join(bits) + " of a stake.")


@_w
async def _x_stake_set(ctx, person, a):
    rec, st = await _stake_of(ctx, person, a["asset"])
    s, es = await ctx.get("assets"), await _es(ctx)
    d, amt = M.day(a.get("date"), "date") or today(ctx), (M.money(a["amount"], "amount") if a.get("amount") not in (None, "") else None)
    meta_keys = [k for k in ("valuation_method", "cost_basis", "stake_percent", "units", "shareholder") if a.get(k) not in (None, "")]
    fresh = amt is None or not [v for v in await s.valuations(person, rec.id) if v.on_date == d and v.amount == amt and v.accepted and v.source == "manual"]
    new = E.StakeRec(**{**st.__dict__})
    if a.get("valuation_method"):
        new.valuation_method = a["valuation_method"]
    if a.get("cost_basis") not in (None, ""):
        new.cost_basis = M.money(a["cost_basis"], "cost_basis")
    if a.get("units") not in (None, ""):
        new.units = E.qty(a["units"], "units")
    if a.get("shareholder"):
        if not st.entity_id:
            raise OpError(STAKE_INVALID)
        row = next((r for r in await es.register(person, st.entity_id) if r.id == str(a["shareholder"]) and r.person == person), None)
        if row is None:
            raise OpError(STAKE_INVALID)
        new.shareholder_id, new.stake_percent = row.id, row.percent
    if a.get("stake_percent") not in (None, ""):
        if new.shareholder_id:
            raise OpError(STAKE_INVALID)                              # a linked stake reads its percentage from the register row
        new.stake_percent = E.pct_any(a["stake_percent"], "stake_percent")
    changed_meta = new != st
    if not changed_meta and not (amt is not None and fresh):
        return "Nothing to change."                                   # idempotent
    await _stake_rev_check(ctx, person, rec, a)
    if changed_meta:
        await es.put_stake(person, new)
    if amt is not None and fresh:
        await s.add_valuation(person, M.Valuation(rec.id, d, amt, rec.currency, "manual", "declared", True, M.text(a.get("note"), "note", 300, required=False)))
    return "Stake updated."


def _v_ne(a):
    return _only(a, {"asset"}, {"asset"})


async def _ne_amount(ctx, person, rec, st):
    if not st.entity_id:
        raise OpError(STAKE_INVALID)
    ent, _m = await _entity(ctx, person, st.entity_id)
    reg = await (await _es(ctx)).register(person, ent.id)
    from .service import stake_percent
    est = calc.net_equity_estimate(ent.equity, stake_percent(st, reg))
    if est is None or ent.currency != rec.currency:
        raise OpError(STAKE_INVALID)                                   # no equity declared, no percentage, or another currency: never converted
    return est, ent.equity_as_of or today(ctx)


@_w
async def _p_ne(ctx, person, a):
    rec, st = await _stake_of(ctx, person, a["asset"])
    await _ne_amount(ctx, person, rec, st)
    return await _stake_prep(ctx, person, rec, "Propose a value from the entity's declared equity and your stake (never below zero). It counts only once you approve it.")


@_w
async def _x_ne(ctx, person, a):
    rec, st = await _stake_of(ctx, person, a["asset"])
    amt, d = await _ne_amount(ctx, person, rec, st)
    s = await ctx.get("assets")
    if [v for v in await s.valuations(person, rec.id) if v.source == "net_equity" and v.on_date == d and v.amount == amt]:
        return "That estimate is already proposed."
    await _stake_rev_check(ctx, person, rec, a)
    await s.add_valuation(person, M.Valuation(rec.id, d, amt, rec.currency, "net_equity", "estimate", False, "", method="net_equity"))
    return "Estimate proposed: it waits for your approval."


# ── movements of a stake (A2) ───────────────────────────────────────────────

def _v_stake_tx(a):
    a = _only(a, {"asset", "transactions", "cost_kind", "remove"}, {"asset", "transactions"})
    t = a["transactions"]
    if not isinstance(t, list) or not 1 <= len(t) <= MAX_BATCH or not all(isinstance(x, str) and M.ID.match(x) for x in t):
        raise OpError(f"transactions is a list of 1 to {MAX_BATCH} movement ids")
    if not a.get("remove") and a.get("cost_kind") not in calc.STAKE_KINDS:
        raise OpError("cost_kind: " + " | ".join(calc.STAKE_KINDS))
    return a


async def _eligible(ctx, person, rec, ids):
    by = {t.id: t for t in await OA._movements(ctx, person)}
    if any(i not in by for i in ids):
        raise OpError("a movement is not one of your readable movements")
    rows = [by[i] for i in ids]
    if rec.scope.startswith("joint:"):
        joint = await OA.joint_accounts(ctx, person)
        if any(r.account not in joint for r in rows):
            raise OpError("a joint stake can only take movements of a joint account")
    return rows


@_w
async def _p_stake_tx(ctx, person, a):
    rec, _st = await _stake_of(ctx, person, a["asset"])
    s = await ctx.get("assets")
    if not a.get("remove"):
        rows = await _eligible(ctx, person, rec, a["transactions"])
        if not all(calc.sign_ok(a["cost_kind"], r.cents) for r in rows):
            raise OpError("the direction of a movement does not fit its kind")
        for l in await s.links(person, None, "transaction"):
            if l.target_id in a["transactions"] and l.asset_id != rec.id:
                raise OpError("a movement is already linked to another asset")
    return await _stake_prep(ctx, person, rec, ("Unlink" if a.get("remove") else f"Link as {a['cost_kind']}") + f" {len(a['transactions'])} movement(s) of a stake.")


@_w
async def _x_stake_tx(ctx, person, a):
    rec, _st = await _stake_of(ctx, person, a["asset"])
    s, es = await ctx.get("assets"), await _es(ctx)
    mine = {l.target_id: l for l in await s.links(person, rec.id, "transaction")}
    if a.get("remove"):
        for i in a["transactions"]:
            if i in mine:
                await s.delete_link(person, mine[i].id)
                await es.delete_flow(person, rec.id, i)
        return "Movements unlinked."
    rows = await _eligible(ctx, person, rec, a["transactions"])
    if not all(calc.sign_ok(a["cost_kind"], r.cents) for r in rows):
        raise OpError("the direction of a movement does not fit its kind")
    await _stake_rev_check(ctx, person, rec, a)
    n = 0
    for r in rows:
        cur = mine.get(r.id)
        if cur and cur.cost_kind == a["cost_kind"]:
            continue
        if cur:
            await s.delete_link(person, cur.id)
        await s.add_link(person, M.Link("transaction", r.id, rec.id, cost_kind=a["cost_kind"], origin="manual", confirmed=True))
        await es.put_flow(person, E.FlowRec(rec.id, r.id, a["cost_kind"], r.day, abs(r.cents) / 100.0))
        n += 1
    return f"{n} movement(s) linked." if n else "Those movements are already linked."


# ── shareholder loans (A4) ──────────────────────────────────────────────────

LOAN_KEYS = {"asset", "loan", "principal_initial", "principal_residual", "residual_as_of", "rate_annual", "maturity_date", "subordinated", "remove"}


def _v_loan(a):
    a = _only(a, LOAN_KEYS, {"asset"})
    if a.get("loan") and not M.ID.match(str(a["loan"])):
        raise OpError("loan is not valid")
    if not a.get("remove"):
        for k in ("principal_initial", "principal_residual", "residual_as_of"):
            if a.get(k) in (None, ""):
                raise OpError(f"{k} is required")
        E.clean_loan(a)
    elif not a.get("loan"):
        raise OpError("loan is required to remove one")
    return a


@_w
async def _p_loan(ctx, person, a):
    rec, st = await _stake_of(ctx, person, a["asset"])
    if a.get("remove"):
        return await _stake_prep(ctx, person, rec, "Remove a shareholder loan.")
    p = await _stake_prep(ctx, person, rec, "Record a shareholder loan at its residual: it is a receivable listed apart from the stake, not discounted, with the credit risk of the company.")
    return p if a.get("loan") else Prepared(rev=p.rev + ":new:" + E.new_id("sln"), preview=p.preview)


@_w
async def _x_loan(ctx, person, a):
    rev = str(a.get("rev") or "")
    frozen = None
    if ":new:" in rev:
        rev, frozen = rev.split(":new:", 1)
        a = {**a, "rev": rev}
    rec, st = await _stake_of(ctx, person, a["asset"])
    es = await _es(ctx)
    if frozen and any(l.id == frozen for l in await es.loans(person, rec.id)):
        return "Loan saved."                                          # idempotent: the same frozen card twice changes nothing
    if a.get("remove"):
        return "Loan removed." if await es.delete_loan(person, str(a["loan"])) else "Nothing to remove."
    await _stake_rev_check(ctx, person, rec, a)
    c = E.clean_loan(a)
    lid = str(a.get("loan") or frozen or E.new_id("sln"))
    await es.put_loan(person, E.LoanRec(lid, rec.id, c["principal_initial"], c["principal_residual"], c["residual_as_of"], st.entity_id, c.get("rate_annual"),
                                        c["maturity_date"], c["subordinated"]))
    return "Loan saved."


# ── what an entity holds (A3) ───────────────────────────────────────────────

def _v_hold(a):
    a = _only(a, {"entity", "asset", "account", "remove"}, {"entity"})
    if bool(a.get("asset")) == bool(a.get("account")):
        raise OpError("name exactly one of asset or account")
    return a


@_w
async def _p_hold(ctx, person, a):
    got = await _entity(ctx, person, a["entity"])
    if a.get("asset"):
        rec = await _rec(ctx, person, a["asset"])
        if rec.category == M.STAKE_CATEGORY:
            raise OpError(STAKE_INVALID)                               # a stake is a holding of the person, never of an entity
    elif not a.get("remove") and str(a["account"]) not in await ctx.accounts(person):
        raise OpError("an account you cannot read")
    return await _prep(ctx, person, got[0].id, ("Stop counting" if a.get("remove") else "Mark") + " an asset or an account as held by the entity: it is counted through your stake, never added to your own totals.")


@_w
async def _x_hold(ctx, person, a):
    rec, _m = await _entity(ctx, person, a["entity"])
    await _check_ent_rev(ctx, person, rec.id, a)
    s = await _es(ctx)
    if a.get("asset"):
        ar = await _rec(ctx, person, a["asset"])
        if ar.category == M.STAKE_CATEGORY:
            raise OpError(STAKE_INVALID)
        kind, ref = "asset", ar.id
    else:
        kind, ref = "account", str(a["account"])
        if not a.get("remove") and ref not in await ctx.accounts(person):
            raise OpError("an account you cannot read")
    if a.get("remove"):
        return "No longer held." if await s.unhold(person, kind, ref) else "Nothing to remove."
    await s.hold(person, E.Holding(rec.id, kind, ref, person))
    return "Marked as held by the entity."


_ALL = [Op("entity_create", _val(_v_create), _p_create, _x_create), Op("entity_update", _val(_v_update), _p_update, _x_update),
        Op("entity_delete", _val(_v_delete), _p_delete, _x_delete), Op("entity_invite", _val(_v_invite), _p_invite, _x_invite),
        Op("entity_accept", _val(_v_accept), _p_accept, _x_accept), Op("entity_leave", _val(_v_leave), _p_leave, _x_leave),
        Op("shareholder_set", _val(_v_shareholder), _p_shareholder, _x_shareholder),
        Op("stake_create", _val(_v_stake_create), _p_stake_create, _x_stake_create), Op("stake_set_value", _val(_v_stake_set), _p_stake_set, _x_stake_set),
        Op("stake_net_equity_estimate", _val(_v_ne), _p_ne, _x_ne), Op("stake_link_transaction", _val(_v_stake_tx), _p_stake_tx, _x_stake_tx),
        Op("shareholder_loan_set", _val(_v_loan), _p_loan, _x_loan), Op("entity_hold", _val(_v_hold), _p_hold, _x_hold)]
ENTITY_OPS: Dict[str, Op] = {o.name: o for o in _ALL}
# what the AGENT may propose (a card): the rest is the person's own screens (SPEC 926.4)
AGENT_OPS = ("entity_create", "shareholder_set", "stake_create", "stake_set_value", "shareholder_loan_set")

# One generic sentence per operation: the card body travels in the push, and SPEC 926.3 keeps names, percentages, amounts and loan figures out of every push.
CARD_TEXT = {
    "entity_create": "Add a company or other entity.", "entity_update": "Change the details of one of your entities.", "entity_delete": "Remove one of your entities.",
    "entity_invite": "Invite someone to one of your entities.", "entity_accept": "Accept an invitation to an entity.", "entity_leave": "Leave an entity or remove a member.",
    "shareholder_set": "Change a row of an entity's register.", "stake_create": "Add a stake to your assets.", "stake_set_value": "Change the value or the details of one of your stakes.",
    "stake_net_equity_estimate": "Propose a value for one of your stakes.", "stake_link_transaction": "Link movements to one of your stakes.",
    "shareholder_loan_set": "Change a shareholder loan of one of your stakes.", "entity_hold": "Mark something as held by an entity.",
}
assert set(CARD_TEXT) == set(ENTITY_OPS)
