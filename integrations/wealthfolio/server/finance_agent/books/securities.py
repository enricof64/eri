# SPDX-License-Identifier: MPL-2.0
"""Slice A, securities and the link between a purchase and the outflow that paid it (docs/dev/eri-finance-settings.md section 3.2).

`security_create` / `security_map` wrap the native portfolio's own functions (instruments are the person's, idempotent on their derived id).
`security_link` ties a BUY of the person's broker account to a bank outflow of another own account:
  1. a one-sided `transfer_link` (kind `investment`): the outflow is «invested», not spent, in every aggregate (SPEC 943.5.8);
  2. the BUY's fee closes the gap to the outflow, by a CORRECTION of the activity (a new row, `supersedes`), so the next recompute makes the cost
     basis equal the outflow to the cent. LOTS ARE DERIVED AND ARE NEVER WRITTEN HERE;
  3. the `security_link` row, last, so a crash between the steps is completed by replaying the same op.
`security_unlink` undoes all three. Nothing is linked automatically (the person confirms every link)."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal
from typing import Any, Dict, List, Optional, Sequence

from ..native.portfolio import entry, instruments as ins
from ..native.portfolio.store import PortfolioError, portfolio_enabled
from ..native.portfolio.types import Activity, ActivityType
from ..plan.opsbase import Op, OpError, Prepared, StaleRequest
from ..plan.types import Link, to_plan_txs
from . import registry
from .ctx import BooksCtx
from .store_a import SecLink
from .util import Unavailable, cents_of, digest, money, need_rev, only, text, tx_id

TOL_MIN_CENTS = 500                  # the largest gap between the outflow and the purchase's cost that the link will absorb: max(5.00, 2%).
TOL_PCT = 2                          # WIDER than the transfer-fee tolerance of SPEC 943.5.5 (min(5.00, 2%)) on purpose: a purchase carries the
                                     # broker's fee, taxes and accrued interest (SPEC 877); the person confirms every link by hand
WINDOW_BEFORE, WINDOW_AFTER = 3, 7   # days between the outflow and the purchase, for the proposals
MAX_PROPOSALS = 3
RANK_BASE = 900                      # corrections made by this module use ranks 900..999 so their fingerprints never collide with an import


def tolerance(gross_cents: int) -> int:
    return max(TOL_MIN_CENTS, gross_cents * TOL_PCT // 100)


# ── the portfolio, as this module needs it ──────────────────────────────────────────────────────────────────────────────

async def _ps(ctx: BooksCtx):
    if not portfolio_enabled():
        raise Unavailable("this needs the native portfolio, which is not enabled on this server (the wrapper keeps its own books)")
    return await ctx.get("portfolio")


def _fee_c(a: Activity) -> int:
    return cents_of(a.fee)


def _gross_c(a: Activity) -> int:
    return cents_of(a.quantity * a.unit_price)


def root_of(acts: Sequence[Activity], act_id: str) -> str:
    """The first row of a correction chain: the id the person first knew (stable across our own corrections)."""
    by_id = {a.id: a for a in acts}
    cur, seen = act_id, set()
    while cur in by_id and by_id[cur].supersedes and by_id[cur].supersedes in by_id and cur not in seen:
        seen.add(cur)
        cur = by_id[cur].supersedes
    return cur


def current_of(acts: Sequence[Activity], root_id: str) -> Optional[Activity]:
    """The effective (last non-voided) row of the chain that starts at `root_id`."""
    nxt = {a.supersedes: a for a in acts if a.supersedes and not a.voided}
    by_id = {a.id: a for a in acts}
    cur = by_id.get(root_id)
    seen = set()
    while cur is not None and cur.id in nxt and cur.id not in seen:
        seen.add(cur.id)
        cur = nxt[cur.id]
    return cur


async def _chain(ps, person: str, activity_id: str):
    a = await ps.activity(person, activity_id)
    if a is None:
        raise OpError("that purchase was not found")
    acts = await ps.activities(person, [a.account_id])
    root = root_of(acts, activity_id)
    cur = current_of(acts, root)
    if cur is None or cur.voided:
        raise OpError("that purchase was removed")
    first = next(x for x in acts if x.id == root)
    return root, first, cur


async def _set_fee(ps, person: str, cur: Activity, fee_cents: int) -> Activity:
    """Correct `cur` with a new fee (a NEW row; the old one stays). Ranks 900.. keep the fingerprint of the correction unique."""
    taken = {x.fingerprint for x in await ps.activities(person, [cur.account_id])}
    for rank in range(RANK_BASE, 1000):
        args = entry.SupersedeArgs(replaces=cur.id, account_id=cur.account_id, day=cur.day, type=cur.type, instrument=cur.instrument,
                                   quantity=cur.quantity, unit_price=cur.unit_price, amount=cur.amount, fee=Decimal(fee_cents) / 100,
                                   tax=cur.tax, currency=cur.currency, fx_rate=cur.fx_rate, subtype=cur.subtype, split_ratio=cur.split_ratio,
                                   note=(cur.note or "")[:300], flow=cur.flow, pair_id=cur.pair_id, rank=rank)
        if entry._to_activity(args, "manual").fingerprint in taken:
            continue
        try:
            await entry.supersede_activity(ps, person, args, created_by="books")
        except PortfolioError as e:
            raise OpError(str(e)[:160]) from None
        acts = await ps.activities(person, [cur.account_id])
        return current_of(acts, root_of(acts, cur.id))
    raise OpError("this purchase was corrected too many times")


# ── the movement side ───────────────────────────────────────────────────────────────────────────────────────────────────

@dataclass
class Plan:
    root: str
    cur: Activity
    broker: str
    gross: int
    fee_before: int
    amount: int
    out_tx: str
    out_account: str
    out_day: Optional[date]
    fee_after: int
    from_link: Optional[Link] = None          # the movement is known only through its (crash-left) transfer link


async def _live_transfer(ctx: BooksCtx, person: str, out_tx: str) -> Optional[Link]:
    links = await ctx.get("links")
    return next((l for l in await links.links(person, ("auto", "confirmed")) if l.out_tx == out_tx or l.in_tx == out_tx), None)


async def _plan(ctx: BooksCtx, person: str, a: Dict[str, Any]) -> Plan:
    ps = await _ps(ctx)
    root, first, cur = await _chain(ps, person, a["activity_id"])
    if cur.type != ActivityType.BUY:
        raise OpError("only a purchase (BUY) is linked to an outflow")
    broker = await ps.account(person, cur.account_id)
    if broker is None:
        raise OpError("that purchase was not found")
    gross, fee_before = _gross_c(cur), _fee_c(first)
    accts = await ctx.accounts(person)
    rows = {t.id: t for t in to_plan_txs(await ctx.txs(person, 400))}
    t = rows.get(a["out_tx"])
    live = await _live_transfer(ctx, person, a["out_tx"])
    if t is None:
        if live is not None and live.kind == "investment" and live.counterpart_account == cur.account_id:
            amount, acc, day = live.amount_cents, live.out_account, live.out_day          # left by a crashed attempt: finish it
            return Plan(root, cur, cur.account_id, gross, fee_before, amount, a["out_tx"], acc, day, amount - gross, live)
        raise StaleRequest("that movement is not there any more")
    if t.cents >= 0:
        raise OpError("a purchase is paid by an outflow (a negative movement)")
    if t.account == cur.account_id or t.account not in accts:
        raise OpError("the outflow must come from one of your other accounts")
    if (accts[t.account].currency or "EUR").upper() != (cur.currency or "").upper():
        raise OpError("the outflow and the purchase are in different currencies: not linked")
    amount = -t.cents
    cost = gross + fee_before
    if amount < cost:
        raise OpError("the outflow is smaller than the cost of the purchase")
    if amount - cost > tolerance(gross):
        raise OpError("the outflow is larger than the purchase by more than the usual fees: check that it is the right one")
    if live is not None and not (live.kind == "investment" and live.counterpart_account == cur.account_id):
        raise StaleRequest("that outflow is already in another transfer")
    return Plan(root, cur, cur.account_id, gross, fee_before, amount, a["out_tx"], t.account, t.day, amount - gross, live)


async def _others_live(ctx: BooksCtx, person: str, p: Plan) -> None:
    sec = await ctx.get("security")
    for l in await sec.links(person, ("confirmed",)):
        if (l.activity_id == p.root) != (l.out_tx == p.out_tx):
            raise StaleRequest("the purchase or the outflow is already linked to another one")


async def _effect(ctx: BooksCtx, person: str) -> str:
    """Say only what is true: the outflow is «invested» only while the plan's transfer filter runs for this person."""
    if await ctx.transfers_on(person):
        return "The outflow stops counting as spending and counts as invested."
    return ("The transfers feature of your plan is off, so the outflow keeps counting as spending until you turn it on; "
            "the link is kept and applies then.")


# ── link ───────────────────────────────────────────────────────────────────────────────────────────────────────────────

def _v_pair(a: Dict[str, Any]) -> Dict[str, Any]:
    only(a, ("activity_id", "out_tx"), "security_link")
    return {"activity_id": text(a.get("activity_id"), 80, "activity_id"), "out_tx": tx_id(a.get("out_tx"))}


async def _existing(ctx: BooksCtx, person: str, a: Dict[str, Any]) -> Optional[SecLink]:
    sec = await ctx.get("security")
    ps = await _ps(ctx)
    root = root_of(await ps.activities(person), a["activity_id"]) if await ps.activity(person, a["activity_id"]) else a["activity_id"]
    return next((l for l in await sec.links(person) if l.activity_id == root and l.out_tx == a["out_tx"]), None)


async def _p_link(ctx: BooksCtx, person: str, a: Dict[str, Any]) -> Prepared:
    sec = await ctx.get("security")
    ex = await _existing(ctx, person, a)
    if ex is not None and ex.live:
        return Prepared(await sec.rev(person, ex.activity_id, a["out_tx"]), "These two are already linked: nothing changes.")
    p = await _plan(ctx, person, a)
    await _others_live(ctx, person, p)
    fee = f" The purchase's fee becomes {money(p.fee_after)} so that its cost equals the outflow." if p.fee_after != _fee_c(p.cur) else ""
    return Prepared(digest(await sec.rev(person, p.root, a["out_tx"]), p.cur.id),
                    f"Link the purchase to the outflow of {money(p.amount)}. " + await _effect(ctx, person) + fee)


async def _e_link(ctx: BooksCtx, person: str, a: Dict[str, Any]) -> str:
    sec, links = await ctx.get("security"), await ctx.get("links")
    ex = await _existing(ctx, person, a)
    if ex is not None and ex.live:
        return "Already linked: nothing changed."
    p = await _plan(ctx, person, a)
    await _others_live(ctx, person, p)
    if a.get("rev") and not p.from_link:
        need_rev(a, digest(await sec.rev(person, p.root, a["out_tx"]), p.cur.id))
    decider = "agent_card" if ctx.actor == "agent_card" else "person"
    # 1. the outflow is invested, not spent
    tl = p.from_link
    if tl is None:
        tl = await links.save_link(person, Link(0, person, p.out_tx, None, p.broker, "investment", "confirmed", 1.0, ("person",), p.amount,
                                                p.out_account, p.broker, p.out_day, None, 0, None, 0, decider))
    # 2. the fee closes the gap (idempotent: nothing to do when the chain already ends with that fee)
    if _fee_c(p.cur) != p.fee_after:
        await _set_fee(await _ps(ctx), person, p.cur, p.fee_after)
    # 3. the record
    await sec.save(person, SecLink(0, person, p.root, p.broker, p.out_tx, p.out_account, p.out_day, p.amount, p.gross, p.fee_before,
                                   p.fee_after, tl.id, "confirmed", decider))
    return "The purchase is linked to the outflow: its cost now equals what you paid. " + await _effect(ctx, person)


# ── unlink ─────────────────────────────────────────────────────────────────────────────────────────────────────────────

def _v_unlink(a: Dict[str, Any]) -> Dict[str, Any]:
    only(a, ("link_id",), "security_unlink")
    try:
        return {"link_id": int(a.get("link_id"))}
    except (TypeError, ValueError):
        raise OpError("link_id is the number of a linked purchase") from None


async def _find(sec, person: str, link_id: int) -> Optional[SecLink]:
    return next((l for l in await sec.links(person) if l.id == link_id), None)


async def _p_unlink(ctx: BooksCtx, person: str, a: Dict[str, Any]) -> Prepared:
    sec = await ctx.get("security")
    l = await _find(sec, person, a["link_id"])
    if l is None:
        raise StaleRequest("that link does not exist")
    if not l.live:
        return Prepared(await sec.rev(person, link_ids=[l.id]), "That purchase is not linked any more: nothing changes.")
    return Prepared(await sec.rev(person, link_ids=[l.id]), "Unlink the purchase: the outflow counts as spending again and the purchase's fee "
                    "goes back to what it was. The pair is remembered and not proposed again.")


async def _e_unlink(ctx: BooksCtx, person: str, a: Dict[str, Any]) -> str:
    sec, links = await ctx.get("security"), await ctx.get("links")
    l = await _find(sec, person, a["link_id"])
    if l is None:
        raise StaleRequest("that link does not exist")
    if l.state == "undone":
        return "Already unlinked: nothing changed."
    if not l.live:
        raise StaleRequest("that purchase is not linked any more")
    need_rev(a, await sec.rev(person, link_ids=[l.id]))
    decider = "agent_card" if ctx.actor == "agent_card" else "person"
    if l.transfer_link_id is not None:
        tl = next((x for x in await links.links(person) if x.id == l.transfer_link_id), None)
        if tl is not None and tl.live:
            await links.set_status(person, tl.id, "undone", decider)
    ps = await _ps(ctx)
    try:
        _root, _first, cur = await _chain(ps, person, l.activity_id)
    except OpError:
        cur = None                                      # the purchase was removed meanwhile: only the overlay is undone
    if cur is not None and _fee_c(cur) != l.fee_before_cents:
        await _set_fee(ps, person, cur, l.fee_before_cents)
    await sec.save(person, SecLink(l.id, person, l.activity_id, l.broker_account, l.out_tx, l.out_account, l.out_day, l.amount_cents,
                                   l.gross_cents, l.fee_before_cents, l.fee_after_cents, l.transfer_link_id, "undone", decider))
    return "The purchase is unlinked: the outflow counts as spending again."


# ── reject ─────────────────────────────────────────────────────────────────────────────────────────────────────────────

async def _p_reject(ctx: BooksCtx, person: str, a: Dict[str, Any]) -> Prepared:
    sec = await ctx.get("security")
    ex = await _existing(ctx, person, a)
    if ex is not None and ex.live:
        raise StaleRequest("that pair is linked: unlink it first")
    return Prepared(await sec.rev(person, a["activity_id"], a["out_tx"]), "Remember that this outflow did not pay this purchase: it will not be proposed again.")


async def _e_reject(ctx: BooksCtx, person: str, a: Dict[str, Any]) -> str:
    sec = await ctx.get("security")
    ps = await _ps(ctx)
    root, _first, _cur = await _chain(ps, person, a["activity_id"])
    ex = next((l for l in await sec.links(person) if l.activity_id == root and l.out_tx == a["out_tx"]), None)
    if ex is not None and ex.live:
        raise StaleRequest("that pair is linked: unlink it first")
    if ex is not None and ex.state == "rejected":
        return "Already rejected: nothing changed."
    await sec.save(person, SecLink(ex.id if ex else 0, person, root, _cur.account_id, a["out_tx"], "", None, 0, 0, 0, 0, None, "rejected",
                                   "agent_card" if ctx.actor == "agent_card" else "person"))
    return "Noted: that outflow will not be proposed for this purchase."


# ── proposals (derived on read, never stored) ───────────────────────────────────────────────────────────────────────────

async def proposals(ctx: BooksCtx, person: str) -> List[Dict[str, Any]]:
    """For each BUY with no live link: up to three candidate outflows of the person's other accounts, closest amount first. Ambiguity is shown."""
    ps = await _ps(ctx)
    sec, links = await ctx.get("security"), await ctx.get("links")
    accts = await ctx.accounts(person)
    txs = [t for t in to_plan_txs(await ctx.txs(person, 400)) if t.cents < 0 and t.account in accts]
    sl = await sec.links(person)
    live_out = {l.out_tx for l in sl if l.live} | {x for l in await links.links(person, ("auto", "confirmed")) for x in (l.out_tx, l.in_tx) if x}
    rejected = {(l.activity_id, l.out_tx) for l in sl if l.state == "rejected"}
    linked_roots = {l.activity_id for l in sl if l.live}
    out: List[Dict[str, Any]] = []
    for pa in await ps.accounts(person):
        acts = await ps.activities(person, [pa.account_id])
        superseded = {a.supersedes for a in acts if a.supersedes}
        for a in acts:
            if a.type != ActivityType.BUY or a.voided or a.id in superseded:
                continue
            root = root_of(acts, a.id)
            if root in linked_roots:
                continue
            first = next(x for x in acts if x.id == root)
            gross, cost = _gross_c(a), _gross_c(a) + _fee_c(first)
            cands = []
            for t in txs:
                if t.id in live_out or t.account == a.account_id or (root, t.id) in rejected:
                    continue
                if (accts[t.account].currency or "EUR").upper() != (a.currency or "").upper():
                    continue
                if not (a.day - timedelta(days=WINDOW_BEFORE) <= t.day <= a.day + timedelta(days=WINDOW_AFTER)):
                    continue
                gap = -t.cents - cost
                if gap < 0 or gap > tolerance(gross):
                    continue
                cands.append((gap, abs((t.day - a.day).days), t.id, t))
            cands.sort(key=lambda c: c[:3])
            if not cands:
                continue
            top = cands[:MAX_PROPOSALS]
            out.append({"activity_id": a.id, "account_id": a.account_id, "day": a.day.isoformat(), "instrument": a.instrument,
                        "ambiguous": len(cands) > 1 and cands[0][:2] == cands[1][:2],
                        "candidates": [{"out_tx": c[2], "account_id": c[3].account, "day": c[3].day.isoformat(), "gap_cents": c[0]} for c in top]})
    return sorted(out, key=lambda r: (r["day"], r["activity_id"]))


# ── securities ─────────────────────────────────────────────────────────────────────────────────────────────────────────

KINDS = ("equity", "etf", "fund", "bond", "cash_equivalent", "crypto", "metal", "manual")


def _v_sec_create(a: Dict[str, Any]) -> Dict[str, Any]:
    only(a, ("name", "currency", "isin", "ticker", "exchange_mic", "kind"), "security_create")
    out: Dict[str, Any] = {"name": text(a.get("name"), 80, "name", empty=True), "currency": text(a.get("currency"), 3, "currency").upper(),
                           "isin": text(a.get("isin"), 12, "isin", empty=True).upper(), "ticker": text(a.get("ticker"), 20, "ticker", empty=True),
                           "exchange_mic": text(a.get("exchange_mic"), 10, "exchange_mic", empty=True).upper(), "kind": a.get("kind") or "equity"}
    if out["kind"] not in KINDS:
        raise OpError("kind is one of " + ", ".join(KINDS))
    if not (out["isin"] or out["ticker"] or out["name"]):
        raise OpError("a security needs an ISIN, a ticker or a name")
    return out


async def _existing_inst(ps, person: str, a: Dict[str, Any]):
    return await ps.instrument(person, ins.instrument_id(person, a["isin"], a["ticker"], a["exchange_mic"], a["name"]))


async def _p_sec_create(ctx: BooksCtx, person: str, a: Dict[str, Any]) -> Prepared:
    ps = await _ps(ctx)
    have = await _existing_inst(ps, person, a)
    return Prepared(digest(have.id if have else None), "That security is already there: its missing details are filled in." if have
                    else f"Add the security «{a['name'] or a['ticker'] or a['isin']}» ({a['currency']}).")


async def _e_sec_create(ctx: BooksCtx, person: str, a: Dict[str, Any]) -> str:
    ps = await _ps(ctx)
    had = await _existing_inst(ps, person, a)
    try:
        await ins.create_instrument(ps, person, currency=a["currency"], name=a["name"], isin=a["isin"], ticker=a["ticker"],
                                    exchange_mic=a["exchange_mic"], kind=a["kind"])
    except PortfolioError as e:
        raise OpError(str(e)[:160]) from None
    return "That security was already there." if had else "The security is added."


def _v_sec_map(a: Dict[str, Any]) -> Dict[str, Any]:
    only(a, ("instrument", "scheme", "value", "exchange_mic"), "security_map")
    out = {"instrument": text(a.get("instrument"), 80, "instrument"), "scheme": text(a.get("scheme"), 40, "scheme"),
           "value": text(a.get("value"), 80, "value"), "exchange_mic": text(a.get("exchange_mic"), 10, "exchange_mic", empty=True).upper()}
    if out["scheme"] not in ("isin", "ticker", "figi"):
        raise OpError("scheme is isin, ticker or figi")
    return out


async def _p_sec_map(ctx: BooksCtx, person: str, a: Dict[str, Any]) -> Prepared:
    ps = await _ps(ctx)
    if await ps.instrument(person, a["instrument"]) is None:
        raise OpError("that security was not found")
    cur = await ps.find_alias(person, a["scheme"], ins.norm_value(a["scheme"], a["value"]), a["exchange_mic"])
    if cur is not None and cur != a["instrument"]:
        raise OpError("this identifier already names another security")
    return Prepared(digest(a["instrument"], cur), "Add the identifier to the security: a statement that uses it will be recognised." if cur is None
                    else "The security already has that identifier: nothing changes.")


async def _e_sec_map(ctx: BooksCtx, person: str, a: Dict[str, Any]) -> str:
    ps = await _ps(ctx)
    if await ps.instrument(person, a["instrument"]) is None:
        raise OpError("that security was not found")
    cur = await ps.find_alias(person, a["scheme"], ins.norm_value(a["scheme"], a["value"]), a["exchange_mic"])
    if cur == a["instrument"]:
        return "The security already has that identifier: nothing changed."
    if cur is not None:
        raise OpError("this identifier already names another security")
    try:
        await entry.map_instrument(ps, person, entry.MapArgs(instrument=a["instrument"], scheme=a["scheme"], value=a["value"],
                                                            exchange_mic=a["exchange_mic"]))
    except PortfolioError as e:
        raise OpError(str(e)[:160]) from None
    return "The identifier is added."


for _op in (Op("security_create", _v_sec_create, _p_sec_create, _e_sec_create), Op("security_map", _v_sec_map, _p_sec_map, _e_sec_map),
            Op("security_link", _v_pair, _p_link, _e_link), Op("security_unlink", _v_unlink, _p_unlink, _e_unlink),
            Op("security_reject", _v_pair, _p_reject, _e_reject)):
    registry.register_op(_op)
