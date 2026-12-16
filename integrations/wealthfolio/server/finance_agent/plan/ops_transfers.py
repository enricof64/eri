# SPDX-License-Identifier: MPL-2.0
"""B1 approved writes (SPEC 943.10 `finance_transfer_write`, 943.11): transfer_link, transfer_unlink, transfer_mark_external,
transfer_rule_set, transfer_confirm_queue (+ `transfer_reject`, for the screens' «No» tap only: not offered to the agent).

Each op: validate -> prepare (current rev + a safe preview of what it does to the numbers) -> execute (idempotent; refuses when the rev
moved). Facts are never touched: a link is an overlay row and `unlink` returns both transactions to ordinary spend and income."""
from __future__ import annotations

import re
from typing import Any, Dict, List

from .. import cashflow
from . import registry, transfers as T, transfer_service as S
from .opsbase import Ctx, Op, OpError, Prepared, StaleRequest
from .store_links import PgLinks
from .types import Link, to_plan_txs

_ID = re.compile(r"^[A-Fa-f0-9]{12}$")
MAX_BATCH = 25
registry.register_store("links", PgLinks)


def _id(v: Any, what: str) -> str:
    s = str(v or "").strip()
    if not _ID.match(s):
        raise OpError(f"{what} is a movement id from the transfers list")
    return s


def _pair(a: Dict[str, Any]) -> Dict[str, str]:
    return {"out_tx": _id(a.get("out_tx"), "out_tx"), "in_tx": _id(a.get("in_tx"), "in_tx")}


def _money(c: int) -> str:
    return f"{abs(c) / 100:.2f}"


async def _index(ctx: Ctx, person: str):
    txs = await ctx.txs(person, 400)
    ptx = to_plan_txs(txs)
    return {t.id: t for t in ptx}, txs


def _effect(o, i) -> str:
    spend = _money(o.cents) if o.tipo == "uscita" else "0.00"
    inc = _money(i.cents) if i.tipo == "entrata" else "0.00"
    return f"After this the spending of the month is {spend} lower and the income {inc} lower."


async def _pair_check(ctx: Ctx, person: str, a: Dict[str, str]):
    idx, _ = await _index(ctx, person)
    o, i = idx.get(a["out_tx"]), idx.get(a["in_tx"])
    if o is None or i is None:
        raise StaleRequest("one of the movements is not there any more")
    if o.cents >= 0 or i.cents <= 0 or o.account == i.account:
        raise OpError("a transfer is an outflow of one of your accounts and an inflow of another one")
    accts = await ctx.accounts(person)
    if o.account not in accts or i.account not in accts:
        raise OpError("both movements must belong to your own accounts")
    return o, i, accts


async def _live(store, person: str):
    return {x for l in await store.links(person, ("auto", "confirmed")) for x in (l.out_tx, l.in_tx) if x}


def _decider(ctx: Ctx) -> str:
    return "agent_card" if ctx.actor == "agent_card" else "person"


# ── link ───────────────────────────────────────────────────────────────────────────────────────────────────────────────

async def _prep_link(ctx: Ctx, person: str, a: Dict[str, Any]) -> Prepared:
    store = await ctx.get("links")
    o, i, _ = await _pair_check(ctx, person, a)
    if {a["out_tx"], a["in_tx"]} & await _live(store, person):
        raise StaleRequest("one of the movements is already in a transfer")
    return Prepared(await store.rev(person, txs=[a["out_tx"], a["in_tx"]]), f"Link a movement of {_money(o.cents)} out of one of your accounts ({o.day.isoformat()}) with "
                    f"the {_money(i.cents)} that came into another one ({i.day.isoformat()}). {_effect(o, i)}")


async def _link_one(ctx: Ctx, person: str, store, a: Dict[str, str], accts, o, i, status="confirmed") -> Link:
    delta = -o.cents - i.cents
    kind = T._kind(accts[o.account], accts[i.account], None)
    link = Link(0, person, o.id, i.id, None, kind, status, 1.0, ("person",), -o.cents, o.account, i.account, o.day, i.day,
                delta if 0 < delta <= 500 else 0, None, 0, _decider(ctx))
    return await store.save_link(person, link)


async def _exec_link(ctx: Ctx, person: str, a: Dict[str, Any]) -> str:
    store = await ctx.get("links")
    if a.get("rev") and a["rev"] != await store.rev(person, txs=[a["out_tx"], a["in_tx"]]):
        existing = [l for l in await store.links(person, ("confirmed", "auto")) if l.out_tx == a["out_tx"] and l.in_tx == a["in_tx"]]
        if existing:
            return "Already linked: nothing changed."
        raise StaleRequest("the transfers changed since the request")
    o, i, accts = await _pair_check(ctx, person, a)
    if any(l.out_tx == o.id and l.in_tx == i.id for l in await store.links(person, ("confirmed", "auto"))):
        return "Already linked: nothing changed."
    if {o.id, i.id} & await _live(store, person):
        raise StaleRequest("one of the movements is already in a transfer")
    await _link_one(ctx, person, store, a, accts, o, i)
    await _learn(store, person)
    return "The two movements are linked as one transfer between your own accounts."


async def _learn(store, person: str) -> None:
    for r in T.learn_rules(await store.links(person), await store.rules(person)):
        await store.add_rule(person, r)


# ── unlink / reject ────────────────────────────────────────────────────────────────────────────────────────────────────

def _v_unlink(a: Dict[str, Any]) -> Dict[str, Any]:
    try:
        return {"link_id": int(a.get("link_id"))}
    except (TypeError, ValueError):
        raise OpError("link_id is the number of a linked transfer") from None


async def _prep_unlink(ctx: Ctx, person: str, a: Dict[str, Any]) -> Prepared:
    store = await ctx.get("links")
    l = next((x for x in await store.links(person) if x.id == a["link_id"] and x.live), None)
    if l is None:
        raise StaleRequest("that transfer is not linked any more")
    return Prepared(await store.rev(person, link_ids=[a["link_id"]]), f"Unlink a transfer of {_money(l.amount_cents)}: both movements go back to ordinary spending "
                    "and income. The pair is remembered and not proposed again.")


async def _exec_unlink(ctx: Ctx, person: str, a: Dict[str, Any]) -> str:
    store = await ctx.get("links")
    l = next((x for x in await store.links(person) if x.id == a["link_id"]), None)
    if l is None:
        raise StaleRequest("that transfer does not exist")
    if l.status == "undone":
        return "Already unlinked: nothing changed."
    if not l.live:
        raise StaleRequest("that transfer is not linked any more")
    done = await store.set_status(person, l.id, "undone", _decider(ctx))
    from datetime import date
    if done is not None:
        await S.undo_effects(store, person, l, date.today())
    return "The transfer is unlinked: both movements are ordinary spending and income again."


def _v_reject(a):
    return _pair(a)


async def _prep_reject(ctx: Ctx, person: str, a):
    store = await ctx.get("links")
    return Prepared(await store.rev(person, txs=[a["out_tx"], a["in_tx"]]), "Remember that these two movements are NOT the same money: they will not be proposed again.")


async def _exec_reject(ctx: Ctx, person: str, a) -> str:
    store = await ctx.get("links")
    if any(l.out_tx == a["out_tx"] and l.in_tx == a["in_tx"] and l.live for l in await store.links(person)):
        raise StaleRequest("that pair is linked: unlink it instead")
    await store.save_link(person, Link(0, person, a["out_tx"], a["in_tx"], None, "internal", "rejected", 0.0, ("person",),
                                       decided_by=_decider(ctx)))
    return "Noted: that pair will not be proposed again."


# ── one-sided external own account ─────────────────────────────────────────────────────────────────────────────────────

def _v_external(a: Dict[str, Any]) -> Dict[str, Any]:
    label = re.sub(r"[\x00-\x1f\x7f]", " ", str(a.get("label") or "")).strip()[:60]
    if not label:
        raise OpError("label names the account of yours that ERI does not read")
    kind = str(a.get("kind") or "other")
    if kind not in ("bank", "savings", "investment", "cash", "loan", "other"):
        raise OpError("kind is bank, savings, investment, cash, loan or other")
    return {"tx": _id(a.get("tx"), "tx"), "label": label, "kind": kind}


async def _prep_external(ctx: Ctx, person: str, a) -> Prepared:
    store = await ctx.get("links")
    idx, _ = await _index(ctx, person)
    t = idx.get(a["tx"])
    if t is None or a["tx"] in await _live(store, person):
        raise StaleRequest("that movement is not available any more")
    return Prepared(await store.rev(person, txs=[a["tx"]]), f"Mark a movement of {_money(t.cents)} ({t.day.isoformat()}) as going to or coming from your own "
                    f"account «{a['label']}», which ERI does not read. It stops counting as spending or income.")


async def _exec_external(ctx: Ctx, person: str, a) -> str:
    store = await ctx.get("links")
    idx, _ = await _index(ctx, person)
    t = idx.get(a["tx"])
    if t is None:
        raise StaleRequest("that movement is not there any more")
    live = [l for l in await store.links(person, ("auto", "confirmed")) if a["tx"] in (l.out_tx, l.in_tx)]
    if live:
        return "Already marked: nothing changed." if live[0].in_tx is None else _raise_stale()
    eid = await store.add_external(person, a["label"], a["kind"])
    kind = "investment" if a["kind"] == "investment" else "external_own"
    await store.save_link(person, Link(0, person, a["tx"], None, f"ext:{eid}", kind, "confirmed", 1.0, ("person", "external"),
                                       abs(t.cents), t.account, "", t.day, None, decided_by=_decider(ctx)))
    return "The movement is marked as one with your own account: it no longer counts as spending or income."


def _raise_stale():
    raise StaleRequest("that movement is already in a transfer")


# ── rules ──────────────────────────────────────────────────────────────────────────────────────────────────────────────

def _v_rule(a: Dict[str, Any]) -> Dict[str, Any]:
    if a.get("delete"):
        try:
            return {"delete": True, "rule_id": int(a.get("rule_id"))}
        except (TypeError, ValueError):
            raise OpError("rule_id is the number of a transfer rule") from None
    out: Dict[str, Any] = {"account_a": str(a.get("account_a") or "")[:100], "account_b": str(a.get("account_b") or "")[:100]}
    if not out["account_a"] or not out["account_b"] or out["account_a"] == out["account_b"]:
        raise OpError("a rule needs two different accounts: the one the money leaves and the one it reaches")
    if a.get("text_pattern"):
        out["text_pattern"] = re.sub(r"[\x00-\x1f\x7f]", " ", str(a["text_pattern"])).strip()[:60]
    if a.get("amount") not in (None, ""):
        try:
            out["amount_cents"] = int(round(float(a["amount"]) * 100))
        except (TypeError, ValueError):
            raise OpError("amount is a number") from None
        if out["amount_cents"] <= 0:
            raise OpError("amount is a positive number")
    cad = str(a.get("cadence") or "")
    if cad and cad not in [c[0] for c in T.CADENCE_DAYS]:
        raise OpError("cadence is one of " + ", ".join(c[0] for c in T.CADENCE_DAYS))
    if cad:
        out["cadence"] = cad
    if a.get("kind"):
        if a["kind"] not in ("internal", "sweep"):
            raise OpError("kind is internal or sweep")
        out["kind"] = a["kind"]
    return out


async def _prep_rule(ctx: Ctx, person: str, a) -> Prepared:
    store = await ctx.get("links")
    if a.get("delete"):
        if not any(r.id == a["rule_id"] for r in await store.rules(person)):
            raise StaleRequest("that rule does not exist any more")
        return Prepared(await store.rev(person, rule_ids=[a["rule_id"]]), "Delete this transfer rule. Transfers already linked stay linked.")
    return Prepared(await store.rev(person, rule_pairs=[(a["account_a"], a["account_b"])]), "Remember a rule: money that leaves the first account and reaches the second one is a transfer "
                    "between your own accounts (a matching pair scores higher, it is still shown to you unless you turned auto-linking on).")


async def _exec_rule(ctx: Ctx, person: str, a) -> str:
    store = await ctx.get("links")
    rules = await store.rules(person)
    if a.get("delete"):
        if not any(r.id == a["rule_id"] for r in rules):
            return "Already deleted: nothing changed."
        if a.get("rev") and a["rev"] != await store.rev(person, rule_ids=[a["rule_id"]]):
            raise StaleRequest("the rule changed since the request")
        await store.delete_rule(person, a["rule_id"])
        return "The rule is deleted. Transfers already linked stay linked."
    for r in rules:
        if (r.account_a, r.account_b, r.text_pattern, r.amount_cents) == (a["account_a"], a["account_b"], a.get("text_pattern", ""), a.get("amount_cents")):
            return "That rule already exists: nothing changed."
    if a.get("rev") and a["rev"] != await store.rev(person, rule_pairs=[(a["account_a"], a["account_b"])]):
        raise StaleRequest("the rules of these accounts changed since the request")
    await store.add_rule(person, a, origin="person")
    return "The rule is saved."


# ── confirm a reviewed batch ───────────────────────────────────────────────────────────────────────────────────────────

def _v_batch(a: Dict[str, Any]) -> Dict[str, Any]:
    pairs = a.get("pairs")
    if not isinstance(pairs, list) or not 1 <= len(pairs) <= MAX_BATCH:
        raise OpError(f"pairs is a list of 1 to {MAX_BATCH} pairs of movement ids")
    out = [_pair(p) for p in pairs if isinstance(p, dict)]
    if len(out) != len(pairs) or len({(p["out_tx"], p["in_tx"]) for p in out}) != len(out):
        raise OpError("pairs holds each pair once, as {out_tx, in_tx}")
    return {"pairs": out}


async def _prep_batch(ctx: Ctx, person: str, a) -> Prepared:
    store = await ctx.get("links")
    live = await _live(store, person)
    lines = []
    for p in a["pairs"]:
        o, i, _ = await _pair_check(ctx, person, p)
        if {p["out_tx"], p["in_tx"]} & live:
            raise StaleRequest("one of the pairs is already linked")
        lines.append(f"{_money(o.cents)} ({o.day.isoformat()} / {i.day.isoformat()})")
    return Prepared(await store.rev(person, txs=[x for p in a["pairs"] for x in (p["out_tx"], p["in_tx"])]), f"Confirm {len(lines)} transfer(s) between your own accounts: " + "; ".join(lines) +
                    ". They stop counting as spending and income.")


async def _exec_batch(ctx: Ctx, person: str, a) -> str:
    store = await ctx.get("links")
    done = 0
    all_tx = [x for p in a["pairs"] for x in (p["out_tx"], p["in_tx"])]
    if a.get("rev") and a["rev"] != await store.rev(person, txs=all_tx):
        if not all(any((l.out_tx, l.in_tx) == (p["out_tx"], p["in_tx"]) for l in await store.links(person, ("confirmed", "auto"))) for p in a["pairs"]):
            raise StaleRequest("the transfers changed since the request")
    for p in a["pairs"]:
        existing = [l for l in await store.links(person, ("confirmed", "auto")) if (l.out_tx, l.in_tx) == (p["out_tx"], p["in_tx"])]
        if existing:
            continue
        o, i, accts = await _pair_check(ctx, person, p)
        if {o.id, i.id} & await _live(store, person):
            raise StaleRequest("one of the pairs is already linked")
        await _link_one(ctx, person, store, p, accts, o, i)
        done += 1
    await _learn(store, person)
    return f"{done} transfer(s) linked." if done else "Already linked: nothing changed."


# ── the auto-link opt-in (943.5.7): the agent may only PROPOSE it, as a card ──────────────────────────────────────────────

def _v_auto(a: Dict[str, Any]) -> Dict[str, Any]:
    if not isinstance(a.get("on"), bool):
        raise OpError("on is true or false")
    return {"on": a["on"]}


async def _prep_auto(ctx: Ctx, person: str, a) -> Prepared:
    store = await ctx.get("links")
    return Prepared("settings", ("Link clear transfers between your own accounts automatically from now on (each one is listed "
                    "and can be undone with one tap)." if a["on"] else "Stop linking transfers automatically: every match becomes a suggestion."))


async def _exec_auto(ctx: Ctx, person: str, a) -> str:
    st = await ctx.get("settings")
    await st.put(person, {"transfers_auto": a["on"]})
    return "Automatic linking is on." if a["on"] else "Automatic linking is off."


for _op in (Op("transfer_link", lambda a: _pair(a), _prep_link, _exec_link),
            Op("transfer_unlink", _v_unlink, _prep_unlink, _exec_unlink),
            Op("transfer_reject", _v_reject, _prep_reject, _exec_reject),
            Op("transfer_mark_external", _v_external, _prep_external, _exec_external),
            Op("transfer_rule_set", _v_rule, _prep_rule, _exec_rule),
            Op("transfer_confirm_queue", _v_batch, _prep_batch, _exec_batch),
            Op("transfer_auto_set", _v_auto, _prep_auto, _exec_auto)):
    registry.register_op(_op)
