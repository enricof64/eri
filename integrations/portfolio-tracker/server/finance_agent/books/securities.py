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

from dataclasses import dataclass, field, replace
from datetime import date, timedelta
from decimal import Decimal
from typing import Any, Dict, List, Optional, Sequence

from ..native.portfolio import entry, instruments as ins
from ..native.portfolio.store import PortfolioError, portfolio_enabled
from ..native.portfolio.types import Activity, ActivityType
from ..plan.opsbase import Op, OpError, Prepared, StaleRequest
from ..plan.types import to_plan_txs
from . import registry
from .ctx import BooksCtx
from .store_a import OverAllocated, SecLink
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

AGENT_REFUSED = "the person confirms an allocation themselves, on the sheet that shows its effect: the agent may only propose it"


def _no_agent(ctx: BooksCtx) -> None:
    if ctx.actor == "agent_card":
        raise OpError(AGENT_REFUSED)


@dataclass
class Plan:
    root: str
    cur: Activity
    first: Activity
    broker: str
    gross: int
    fee_before: int
    cost: int                         # gross + the declared fee: what the purchase costs before any correction
    out_tx: str
    out_account: str
    out_day: Optional[date]
    out_total: int                    # |outflow|
    currency: str
    out_text: str
    live_out: int                     # allocated on this outflow by OTHER purchases
    live_act: int                     # allocated to this purchase by OTHER outflows
    mine: Optional[SecLink]           # the live allocation of this very pair, if any
    hints: List[str] = field(default_factory=list)   # words that would point a movement's text at this security or its broker


async def _plan(ctx: BooksCtx, person: str, a: Dict[str, Any]) -> Plan:
    ps = await _ps(ctx)
    root, first, cur = await _chain(ps, person, a["activity_id"])
    if cur.type != ActivityType.BUY:
        raise OpError("only a purchase (BUY) is funded by an outflow")
    broker = await ps.account(person, cur.account_id)
    if broker is None:
        raise OpError("that purchase was not found")
    gross, fee_before = _gross_c(cur), _fee_c(first)
    accts = await ctx.accounts(person)
    rows = {t.id: t for t in to_plan_txs(await ctx.txs(person, 400))}
    t = rows.get(a["out_tx"])
    sec = await ctx.get("security")
    sl = await sec.links(person, ("confirmed",))
    mine = next((l for l in sl if l.activity_id == root and l.out_tx == a["out_tx"]), None)
    if t is None:
        if mine is None:
            raise StaleRequest("that movement is not there any more")
        raise StaleRequest("that movement is not in the feed any more: unlink it from the list of allocations")
    if t.cents >= 0:
        raise OpError("a purchase is paid by an outflow (a negative movement)")
    if t.account == cur.account_id or t.account not in accts:
        raise OpError("the outflow must come from one of your other accounts")
    ccy = (accts[t.account].currency or "EUR").upper()
    if ccy != (cur.currency or "").upper():
        raise OpError("the outflow and the purchase are in different currencies: not linked (the allocation is in the outflow's currency and no conversion is done)")
    links = await ctx.get("links")
    if any(a["out_tx"] in (l.out_tx, l.in_tx) for l in await links.links(person, ("auto", "confirmed"))):
        raise StaleRequest("that outflow is already part of a transfer between your own accounts")
    live_out = sum(l.amount_cents for l in sl if l.out_tx == a["out_tx"] and l is not mine)
    live_act = sum(l.amount_cents for l in sl if l.activity_id == root and l is not mine)
    from .ranker import _words
    inst = await ps.instrument(person, cur.instrument) if cur.instrument else None
    names = [x.name for x in await (await ctx.get("native")).accounts(person) if x.id == cur.account_id] if "native" in ctx._stores or ctx.request else []
    hints = _words(" ".join([inst.isin, inst.ticker, inst.name] if inst else []) + " " + " ".join(names))
    return Plan(root, cur, first, cur.account_id, gross, fee_before, gross + fee_before, a["out_tx"], t.account, t.day, -t.cents, ccy, t.desc or "",
                live_out, live_act, mine, hints)


def _amount(a: Dict[str, Any], p: Plan) -> int:
    """The amount to allocate: the one the person typed, else the most that fits both sides."""
    cap_out = p.out_total - p.live_out
    cap_act = p.cost + tolerance(p.gross) - p.live_act
    need = p.cost - p.live_act
    default = cap_out if need <= cap_out <= need + tolerance(p.gross) else min(cap_out, need)       # the whole outflow when it is the purchase plus its fees
    want = a.get("amount_cents") or max(0, default)
    if want <= 0:
        raise OpError("nothing is left to allocate: the outflow is fully allocated or the purchase is fully funded")
    if want > cap_out:
        raise OpError("that outflow has less left than this amount: the allocations of an outflow never exceed its amount")
    if want > cap_act:
        raise OpError("this purchase needs less than that: its allocations never exceed its cost plus the usual fees")
    return want


def _checks(p: Plan, amount: int) -> List[Dict[str, str]]:
    """Every consistency check with its verdict. `warn` entries must be acknowledged by the person on the sheet before anything is written."""
    out: List[Dict[str, str]] = []

    def add(code: str, level: str, text: str) -> None:
        out.append({"code": code, "level": level, "text": text})
    add("currency", "ok", f"Same currency on both sides ({p.currency}).")
    days = (p.out_day - p.cur.day).days if p.out_day else 0
    if days > 3:
        add("date_after", "warn", f"The outflow is dated {days} days AFTER the purchase.")
    elif days < -10:
        add("date_before", "warn", f"The outflow is dated {-days} days before the purchase.")
    else:
        add("date", "ok", "The dates are close.")
    total = p.live_act + amount
    if total < p.cost:
        add("partial_purchase", "warn", f"This funds only part of the purchase: {money(p.cost - total)} of its {money(p.cost)} stay to be funded, and its cost basis is not corrected yet.")
    elif total > p.cost:
        add("fee_correction", "warn", f"The allocations exceed the declared cost by {money(total - p.cost)}: the purchase's fee becomes {money(total - p.gross)} to match what you paid.")
    else:
        add("funded", "ok", "The purchase is exactly funded.")
    rest = p.out_total - p.live_out - amount
    if rest > 0:
        add("outflow_rest", "ok", f"{money(rest)} of the outflow stay unallocated and keep counting as spending until you allocate them.")
    txt = (p.out_text or "").upper()
    if txt and not any(w in txt for w in p.hints):
        add("no_hint", "warn", "Nothing in the movement's text points at this security or at the broker: check it is the right movement.")
    return out


def _need_ack(checks: List[Dict[str, str]], a: Dict[str, Any]) -> None:
    warn = {c["code"] for c in checks if c["level"] == "warn"}
    missing = sorted(warn - set(a.get("ack") or ()))
    if missing:
        raise OpError("confirm each warning on the sheet first: " + ", ".join(missing))


async def sheet(ctx: BooksCtx, person: str, a: Dict[str, Any]) -> Dict[str, Any]:
    """The confirmation sheet: the exact effect of the allocation, before anything is written."""
    p = await _plan(ctx, person, a)
    amount = _amount(a, p)
    total = p.live_act + amount
    fee_after = total - p.gross if total >= p.cost else p.fee_before
    ps = await _ps(ctx)
    lots = [l.id for l in await ps.lots(person, p.broker) if l.origin_activity_id == p.cur.id]
    return {"purchase": {"activity_id": p.root, "day": p.cur.day.isoformat(), "currency": p.cur.currency, "gross_cents": p.gross,
                         "declared_fee_cents": p.fee_before, "cost_cents": p.cost, "allocated_before_cents": p.live_act},
            "outflow": {"out_tx": p.out_tx, "account_id": p.out_account, "day": p.out_day.isoformat() if p.out_day else None, "currency": p.currency,
                        "amount_cents": p.out_total, "allocated_before_cents": p.live_out, "allocated_after_cents": p.live_out + amount,
                        "unallocated_after_cents": p.out_total - p.live_out - amount},
            "allocation": {"amount_cents": amount, "currency": p.currency},
            "effect": {"invested_cents": amount, "stays_spending_cents": p.out_total - p.live_out - amount,
                       "fee_before_cents": _fee_c(p.cur), "fee_after_cents": fee_after,
                       "cost_basis_before_cents": p.gross + _fee_c(p.cur), "cost_basis_after_cents": p.gross + fee_after,
                       "lots_created": 0, "lots_fed": lots,
                       "lots_note": "No lot is created or written: the purchase already makes its lot, rebuilt at the next recompute with the corrected fee."},
            "funding": {"allocated_after_cents": total, "needed_cents": p.cost, "funded": total >= p.cost},
            "checks": _checks(p, amount)}


# ── link ───────────────────────────────────────────────────────────────────────────────────────────────────────────────

def _v_link(a: Dict[str, Any]) -> Dict[str, Any]:
    only(a, ("activity_id", "out_tx", "amount", "ack"), "security_link")
    out: Dict[str, Any] = {"activity_id": text(a.get("activity_id"), 80, "activity_id"), "out_tx": tx_id(a.get("out_tx"))}
    if a.get("amount") not in (None, ""):
        if isinstance(a["amount"], bool) or not isinstance(a["amount"], (str, int)):
            raise OpError("amount is a number written as text, for example \"10000.00\"")
        try:
            d = Decimal(str(a["amount"]).strip())
        except Exception:  # noqa: BLE001
            raise OpError("amount is a number written as text, for example \"10000.00\"") from None
        if not d.is_finite() or d <= 0 or d != d.quantize(Decimal("0.01")):
            raise OpError("amount is positive with at most two decimals")
        out["amount_cents"] = cents_of(d)
    ack = a.get("ack") or []
    if not isinstance(ack, list) or not all(isinstance(x, str) and len(x) <= 30 for x in ack) or len(ack) > 20:
        raise OpError("ack is the list of warning codes shown on the sheet")
    out["ack"] = sorted(set(ack))
    return out


def _v_pair(a: Dict[str, Any]) -> Dict[str, Any]:
    only(a, ("activity_id", "out_tx"), "security_reject")
    return {"activity_id": text(a.get("activity_id"), 80, "activity_id"), "out_tx": tx_id(a.get("out_tx"))}


async def _p_link(ctx: BooksCtx, person: str, a: Dict[str, Any]) -> Prepared:
    _no_agent(ctx)
    sec = await ctx.get("security")
    p = await _plan(ctx, person, a)
    if p.mine is not None and (not a.get("amount_cents") or a["amount_cents"] == p.mine.amount_cents):
        return Prepared(await sec.rev(person, p.root, a["out_tx"]), "These two are already linked for that amount: nothing changes.")
    if p.mine is not None:
        raise StaleRequest("these two are already linked for another amount: unlink them first, then allocate again")
    amount = _amount(a, p)
    sh = await sheet(ctx, person, a)
    eff = await _effect(ctx, person)
    return Prepared(digest(await sec.rev(person, p.root, a["out_tx"]), p.cur.id, amount),
                    f"Allocate {money(amount)} {p.currency} of this outflow to the purchase. {eff} Cost basis {money(sh['effect']['cost_basis_before_cents'])} -> "
                    f"{money(sh['effect']['cost_basis_after_cents'])}. Unallocated on the outflow after this: {money(sh['outflow']['unallocated_after_cents'])}.")


async def _effect(ctx: BooksCtx, person: str) -> str:
    """Say only what is true: the allocated part is «invested» only while the plan's transfer filter runs for this person."""
    if await ctx.transfers_on(person):
        return "The allocated part stops counting as spending and counts as invested."
    return ("The transfers feature of your plan is off, so the outflow keeps counting as spending until you turn it on; "
            "the allocation is kept and applies then.")


async def sync_fee(ctx: BooksCtx, person: str, root: str) -> None:
    """The purchase's fee, DERIVED from its live allocations: once they cover the declared cost the fee is what was paid minus the gross; before,
    it is the declared one. Idempotent: it corrects nothing when the chain already ends with the right fee (so replaying a half-done link finishes it)."""
    ps = await _ps(ctx)
    sec = await ctx.get("security")
    _root, first, cur = await _chain(ps, person, root)
    total = sum(l.amount_cents for l in await sec.links(person, ("confirmed",)) if l.activity_id == root)
    gross, fee_before = _gross_c(cur), _fee_c(first)
    target = total - gross if total >= gross + fee_before else fee_before
    if _fee_c(cur) != target:
        await _set_fee(ps, person, cur, target)


async def _e_link(ctx: BooksCtx, person: str, a: Dict[str, Any]) -> str:
    _no_agent(ctx)
    sec = await ctx.get("security")
    p = await _plan(ctx, person, a)
    if p.mine is not None:
        if a.get("amount_cents") and a["amount_cents"] != p.mine.amount_cents:
            raise StaleRequest("these two are already linked for another amount: unlink them first, then allocate again")
        await sync_fee(ctx, person, p.root)                         # a replay completes a half-done link
        return "Already linked: nothing changed."
    amount = _amount(a, p)
    if not a.get("rev"):
        raise OpError("confirm the sheet first: ask for the preview and send its revision back")
    need_rev(a, digest(await sec.rev(person, p.root, a["out_tx"]), p.cur.id, amount))
    _need_ack(_checks(p, amount), a)
    try:
        await sec.allocate(person, SecLink(0, person, p.root, p.broker, p.out_tx, p.out_account, p.out_day, amount, p.out_total, p.currency,
                                          p.cur.id, "confirmed"), p.out_total, p.cost + tolerance(p.gross))
    except OverAllocated as e:
        raise StaleRequest(str(e)) from None
    await sync_fee(ctx, person, p.root)
    return "The allocation is saved: the purchase's cost now matches what you paid. " + await _effect(ctx, person)


# ── unlink ─────────────────────────────────────────────────────────────────────────────────────────────────────────────

def _v_unlink(a: Dict[str, Any]) -> Dict[str, Any]:
    only(a, ("link_id",), "security_unlink")
    try:
        return {"link_id": int(a.get("link_id"))}
    except (TypeError, ValueError):
        raise OpError("link_id is the number of an allocation") from None


async def _find(sec, person: str, link_id: int) -> Optional[SecLink]:
    return next((l for l in await sec.links(person) if l.id == link_id), None)


async def _p_unlink(ctx: BooksCtx, person: str, a: Dict[str, Any]) -> Prepared:
    _no_agent(ctx)
    sec = await ctx.get("security")
    l = await _find(sec, person, a["link_id"])
    if l is None:
        raise StaleRequest("that allocation does not exist")
    if not l.live:
        return Prepared(await sec.rev(person, link_ids=[l.id]), "That allocation is not linked any more: nothing changes.")
    return Prepared(await sec.rev(person, link_ids=[l.id]), f"Remove the allocation of {money(l.amount_cents)}: that part of the outflow counts as spending "
                    "again and the purchase's fee goes back to what the remaining allocations justify. The pair is remembered and not proposed again.")


async def _e_unlink(ctx: BooksCtx, person: str, a: Dict[str, Any]) -> str:
    _no_agent(ctx)
    sec = await ctx.get("security")
    l = await _find(sec, person, a["link_id"])
    if l is None:
        raise StaleRequest("that allocation does not exist")
    if l.state == "undone":
        await sync_fee(ctx, person, l.activity_id) if await _chain_ok(ctx, person, l.activity_id) else None
        return "Already unlinked: nothing changed."
    if not l.live:
        raise StaleRequest("that allocation is not linked any more")
    need_rev(a, await sec.rev(person, link_ids=[l.id]))
    await sec.save(person, replace(l, state="undone"))
    if await _chain_ok(ctx, person, l.activity_id):                 # the purchase may have been removed meanwhile: only the overlay is undone
        await sync_fee(ctx, person, l.activity_id)
    return "The allocation is removed: that part of the outflow counts as spending again."


async def _chain_ok(ctx: BooksCtx, person: str, root: str) -> bool:
    try:
        await _chain(await _ps(ctx), person, root)
        return True
    except OpError:
        return False


# ── reject ─────────────────────────────────────────────────────────────────────────────────────────────────────────────

async def _p_reject(ctx: BooksCtx, person: str, a: Dict[str, Any]) -> Prepared:
    _no_agent(ctx)
    sec = await ctx.get("security")
    ex = await _existing(ctx, person, a)
    if ex is not None and ex.live:
        raise StaleRequest("that pair is linked: unlink it first")
    return Prepared(await sec.rev(person, a["activity_id"], a["out_tx"]), "Remember that this outflow did not pay this purchase: it will not be proposed again.")


async def _existing(ctx: BooksCtx, person: str, a: Dict[str, Any]) -> Optional[SecLink]:
    sec = await ctx.get("security")
    ps = await _ps(ctx)
    root = root_of(await ps.activities(person), a["activity_id"]) if await ps.activity(person, a["activity_id"]) else a["activity_id"]
    return next((l for l in await sec.links(person) if l.activity_id == root and l.out_tx == a["out_tx"]), None)


async def _e_reject(ctx: BooksCtx, person: str, a: Dict[str, Any]) -> str:
    _no_agent(ctx)
    sec = await ctx.get("security")
    ps = await _ps(ctx)
    root, _first, cur = await _chain(ps, person, a["activity_id"])
    ex = next((l for l in await sec.links(person) if l.activity_id == root and l.out_tx == a["out_tx"]), None)
    if ex is not None and ex.live:
        raise StaleRequest("that pair is linked: unlink it first")
    if ex is not None and ex.state == "rejected":
        return "Already rejected: nothing changed."
    await sec.save(person, SecLink(ex.id if ex else 0, person, root, cur.account_id, a["out_tx"], "", None, 1, 0, cur.currency or "EUR", cur.id, "rejected"))
    return "Noted: that outflow will not be proposed for this purchase."


# ── proposals (derived on read, never stored; the person chooses) ───────────────────────────────────────────────────────

async def proposals(ctx: BooksCtx, person: str, ranker: Any = None) -> List[Dict[str, Any]]:
    """For each BUY not fully funded: the outflows of the person's other accounts that could fund part of it, ranked (date, amount on what is
    LEFT on both sides, hints in the movement's text). The ranking orders what is shown; nothing is linked."""
    from .ranker import Outflow, PythonRanker, Purchase
    ranker = ranker or PythonRanker()
    ps = await _ps(ctx)
    sec = await ctx.get("security")
    accts = await ctx.accounts(person)
    raw = await ctx.txs(person, 400)
    txs = [t for t in to_plan_txs(raw) if t.cents < 0 and t.account in accts]
    links = await ctx.get("links")
    in_transfer = {x for l in await links.links(person, ("auto", "confirmed")) for x in (l.out_tx, l.in_tx) if x}
    sl = await sec.links(person)
    live = [l for l in sl if l.live]
    rejected = {(l.activity_id, l.out_tx) for l in sl if l.state == "rejected"}
    out: List[Dict[str, Any]] = []
    for pa in await ps.accounts(person):
        acts = await ps.activities(person, [pa.account_id])
        superseded = {a.supersedes for a in acts if a.supersedes}
        broker_name = next((a.name for a in await (await ctx.get("native")).accounts(person) if a.id == pa.account_id), "") if "native" in ctx._stores or ctx.request else ""
        for a in acts:
            if a.type != ActivityType.BUY or a.voided or a.id in superseded:
                continue
            root = root_of(acts, a.id)
            first = next(x for x in acts if x.id == root)
            gross = _gross_c(a)
            cost = gross + _fee_c(first)
            allocated = sum(l.amount_cents for l in live if l.activity_id == root)
            need = cost - allocated
            if need <= 0:
                continue
            inst = await ps.instrument(person, a.instrument) if a.instrument else None
            purchase = Purchase(a.day, need, tolerance(gross), inst.isin if inst else "", inst.ticker if inst else "", inst.name if inst else "", broker_name)
            cands = []
            for t in txs:
                if t.id in in_transfer or t.account == a.account_id or (root, t.id) in rejected:
                    continue
                if (accts[t.account].currency or "EUR").upper() != (a.currency or "").upper() or abs((t.day - a.day).days) > 14:
                    continue
                left = -t.cents - sum(l.amount_cents for l in live if l.out_tx == t.id)
                if left > 0 and not any(l.activity_id == root and l.out_tx == t.id for l in live):
                    cands.append(Outflow(t.id, t.day, left, t.desc))
            ranked = ranker.rank(purchase, cands)[:MAX_PROPOSALS]
            if not ranked:
                continue
            by = {c.tx_id: t for t in txs for c in cands if c.tx_id == t.id}
            out.append({"activity_id": a.id, "account_id": a.account_id, "day": a.day.isoformat(), "instrument": a.instrument, "needed_cents": need,
                        "ambiguous": len(ranked) > 1 and abs(ranked[0].score - ranked[1].score) < 0.02,
                        "candidates": [{"out_tx": r.tx_id, "account_id": by[r.tx_id].account, "day": by[r.tx_id].day.isoformat(), "score": r.score,
                                        "suggested_amount_cents": r.suggested_cents, "reasons": list(r.reasons)} for r in ranked]})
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
            Op("security_link", _v_link, _p_link, _e_link), Op("security_unlink", _v_unlink, _p_unlink, _e_unlink),
            Op("security_reject", _v_pair, _p_reject, _e_reject)):
    registry.register_op(_op)
registry.SHEETS["security_link"] = sheet
