# SPDX-License-Identifier: MPL-2.0
"""Slice A, the sale side: which purchase lots a sale relieved (docs/dev/eri-finance-settings.md section 3.2.1).

A SELL relieves lots by the account's cost-basis method, FIFO unless the account says otherwise. `sale_match` lets the person say «of THIS sale,
N units come from THAT purchase»: a manual, PARTIAL match (the named lots first, the method relieves the rest of the sale). It is an input fact
of the recompute (`EngineConfig.lot_matches`), stored by the portfolio store; lots and disposals stay derived and are never written here, so
undoing a match and recomputing gives back exactly the default. The sheet replays the account twice, with and without the match, and shows
both realised gains. Realised gain is the engine's `proceeds - cost relieved`: no tax rule of any country lives here.
The agent may only propose (it is refused on a card); the database refuses `decided_by <> 'person'`; every write is audited by operation name only."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from typing import Any, Dict, List, Optional, Tuple

from ..native.portfolio.lots import EngineConfig, MATCH_UNUSABLE, effective
from ..native.portfolio.matching import LotMatch, OverMatched, Outcome, open_lots_on, outcomes, realised_total
from ..native.portfolio.store import PortfolioAccount
from ..native.portfolio.types import Activity, ActivityType, CostMethod, ZERO
from ..plan.opsbase import Op, OpError, Prepared, StaleRequest
from . import registry
from .ctx import BooksCtx
from .securities import _no_agent, _ps, current_of, root_of
from .util import cents_of, digest, money, need_rev, only, text

UNIT_PLACES = Decimal("1e-8")


def _units(v: Any, what: str = "units") -> Decimal:
    if isinstance(v, bool) or not isinstance(v, (str, int)):
        raise OpError(f"{what} is a number written as text, for example \"12.5\"")
    try:
        d = Decimal(str(v).strip())
    except Exception:  # noqa: BLE001
        raise OpError(f"{what} is a number written as text, for example \"12.5\"") from None
    if not d.is_finite() or d <= 0 or d != d.quantize(UNIT_PLACES):
        raise OpError(f"{what} is positive with at most eight decimals")
    return d


def _fmt(d: Decimal) -> str:
    s = format(d.normalize(), "f")
    return s


@dataclass
class Plan:
    person: str
    root: str                          # the sale as the person knows it
    sale: Activity                     # its effective row
    acct: PortfolioAccount
    acts: List[Activity]
    cfg: EngineConfig
    matches: List[LotMatch]            # every match of the account, live or not
    lot_root: str
    opened_on: date
    lot_open: Decimal                  # units of the lot open just before this sale (other sales' matches applied)
    lot_initial: Decimal
    mine: Optional[LotMatch]
    on_sale: Decimal                   # matched to this sale by OTHER lots
    units: Decimal = ZERO
    hints: List[str] = field(default_factory=list)

    @property
    def live(self) -> List[LotMatch]:
        return [m for m in self.matches if m.live]

    def without(self) -> List[LotMatch]:
        """The live matches with this very pair taken out (the baseline of «before»)."""
        return [m for m in self.live if m.pair != (self.root, self.lot_root, self.opened_on)]

    def with_(self) -> List[LotMatch]:
        new = LotMatch(0, self.person, self.acct.account_id, self.root, self.lot_root, self.opened_on, self.units, self.sale.day)
        return self.without() + [new]


async def _load(ctx: BooksCtx, person: str, activity_id: str) -> Tuple[Any, str, Activity, PortfolioAccount, List[Activity], EngineConfig]:
    ps = await _ps(ctx)
    a = await ps.activity(person, activity_id)
    if a is None:
        raise OpError("that sale was not found")
    acct = await ps.account(person, a.account_id)
    if acct is None:
        raise OpError("that sale was not found")
    acts = await ps.activities(person, [a.account_id])
    root = root_of(acts, activity_id)
    cur = current_of(acts, root)
    if cur is None or cur.voided:
        raise OpError("that sale was removed")
    if cur.type != ActivityType.SELL:
        raise OpError("only a sale (SELL) is matched to purchase lots")
    cfg = EngineConfig(base_currency=acct.base_currency.upper(), cost_method=acct.cost_basis_method)
    return ps, root, cur, acct, acts, cfg


async def _plan(ctx: BooksCtx, person: str, a: Dict[str, Any]) -> Plan:
    ps, root, sale, acct, acts, cfg = await _load(ctx, person, a["activity_id"])
    if acct.cost_basis_method == CostMethod.AVERAGE:
        raise OpError("this account uses the average method, which has no separate lots to match: change the method first")
    matches = await ps.lot_matches(person, acct.account_id)
    lot_root = root_of(acts, a["lot_activity_id"]) if any(x.id == a["lot_activity_id"] for x in acts) else a["lot_activity_id"]
    mine_live = [m for m in matches if m.live and m.sell_root == root and m.lot_root == lot_root]
    cands = [c for c in open_lots_on(acts, cfg, sale.day, sale.instrument, acct.account_id, [m for m in matches if m.live and m.pair not in
                                                                                         {x.pair for x in mine_live}], exclude_sell=root)
             if c[0] == lot_root]
    if a.get("lot_opened_on") is not None:
        cands = [c for c in cands if c[1] == a["lot_opened_on"]]
    if not cands:
        raise OpError("that purchase (or opening balance, or transfer in) has no units of this security open on the day of the sale")
    if len({c[1] for c in cands}) > 1:
        raise OpError("that lot was carried in several pieces by a transfer: say which one with lot_opened_on (the day the piece opened)")
    _r, opened, open_units, initial = cands[0]
    mine = next((m for m in matches if m.sell_root == root and m.lot_root == lot_root and m.lot_opened_on == opened), None)
    on_sale = sum((m.units for m in matches if m.live and m.sell_root == root and m is not mine), ZERO)
    p = Plan(person, root, sale, acct, acts, cfg, matches, lot_root, opened, open_units, initial, mine, on_sale)
    inst = await ps.instrument(person, sale.instrument) if sale.instrument else None
    p.hints = [inst.name] if inst and inst.name else []
    p.units = _want(a, p)
    return p


def _want(a: Dict[str, Any], p: Plan) -> Decimal:
    """The units to match: the ones typed, else the most that fits the sale and the lot."""
    room_sale = p.sale.quantity - p.on_sale
    want = a.get("units") if a.get("units") is not None else min(room_sale, p.lot_open)
    if want <= 0:
        raise OpError("nothing is left to match: the sale is fully matched or the purchase has no units left")
    if want > room_sale:
        raise OpError("this sale has fewer units left to match: the matches of a sale never exceed its quantity")
    if want > p.lot_open:
        raise OpError("that purchase has fewer units open on the day of the sale")
    return want


def _checks(p: Plan, before: Outcome, after: Outcome, rb: Decimal, ra: Decimal) -> List[Dict[str, str]]:
    out: List[Dict[str, str]] = []

    def add(code: str, level: str, text_: str) -> None:
        out.append({"code": code, "level": level, "text": text_})
    rest = p.sale.quantity - p.on_sale - p.units
    if rest > 0:
        add("method_rest", "ok", f"{_fmt(rest)} of the sale's {_fmt(p.sale.quantity)} units are not matched: your cost-basis method ({after.method}) relieves them.")
    else:
        add("fully_matched", "ok", "Every unit of the sale is matched by hand.")
    if after.realised != before.realised:
        add("gain_changes", "warn", f"The realised gain of this sale changes from {money(cents_of(before.realised))} to {money(cents_of(after.realised))} "
                                    f"{p.sale.currency}{' (a loss)' if after.realised < 0 else ''}.")
    else:
        add("gain_same", "ok", "The realised gain of this sale does not change.")
    if ra != rb and (ra - rb) != (after.realised - before.realised):
        add("later_sales_change", "warn", "Other sales of this security take different lots because of this match: the account's realised gain on it "
                                          f"moves from {money(cents_of(rb))} to {money(cents_of(ra))} {p.sale.currency}.")
    return out


def _need_ack(checks: List[Dict[str, str]], a: Dict[str, Any]) -> None:
    warn = {c["code"] for c in checks if c["level"] == "warn"}
    missing = sorted(warn - set(a.get("ack") or ()))
    if missing:
        raise OpError("confirm each warning on the sheet first: " + ", ".join(missing))


def _piece(pc) -> Dict[str, Any]:
    return {"lot_activity_id": pc.lot_root, "opened_on": pc.opened_on.isoformat(), "units": _fmt(pc.units), "cost_cents": cents_of(pc.cost),
            "proceeds_cents": cents_of(pc.proceeds), "realised_cents": cents_of(pc.realised), "by_hand": pc.manual}


def _replay(p: Plan):
    """(without, with, account realised without, with) for this security: the two replays of the sheet."""
    b = outcomes(p.acts, p.cfg, p.without())[p.root]
    a = outcomes(p.acts, p.cfg, p.with_())[p.root]
    rb = realised_total(p.acts, p.cfg, p.without(), p.sale.instrument)
    ra = realised_total(p.acts, p.cfg, p.with_(), p.sale.instrument)
    return b, a, rb, ra


def _unusable(after: Outcome) -> None:
    if MATCH_UNUSABLE in after.issues:
        raise OpError("the replay cannot apply that match (a lot is not open that day or holds fewer units): nothing was changed")


def _broken(acts, cfg, matches) -> set:
    """The sales whose hand matches the replay cannot apply."""
    return {r for r, o in outcomes(acts, cfg, matches).items() if MATCH_UNUSABLE in o.issues}


def _no_collateral(p: Plan) -> None:
    """A match (or an undo) changes which lots the OTHER sales find open: refuse when it would leave another sale's match unusable."""
    newly = _broken(p.acts, p.cfg, p.with_()) - _broken(p.acts, p.cfg, p.without()) - {p.root}
    if newly:
        raise OpError("this would leave another sale's match without the units it names: undo or change that match first")


async def sheet(ctx: BooksCtx, person: str, a: Dict[str, Any]) -> Dict[str, Any]:
    """The confirmation sheet: the exact effect of the match, before anything is written."""
    p = await _plan(ctx, person, a)
    before, after, rb, ra = _replay(p)
    _unusable(after)
    _no_collateral(p)
    return {"sale": {"activity_id": p.root, "day": p.sale.day.isoformat(), "instrument": p.sale.instrument, "units": _fmt(p.sale.quantity),
                     "currency": p.sale.currency, "method": after.method, "matched_by_hand_before": _fmt(p.on_sale)},
            "lot": {"activity_id": p.lot_root, "opened_on": p.opened_on.isoformat(), "units_open_before_sale": _fmt(p.lot_open), "units_opened_with": _fmt(p.lot_initial)},
            "match": {"units": _fmt(p.units)},
            "effect": {"pieces_before": [_piece(x) for x in before.pieces], "pieces_after": [_piece(x) for x in after.pieces],
                       "proceeds_cents": cents_of(after.proceeds), "cost_before_cents": cents_of(before.cost), "cost_after_cents": cents_of(after.cost),
                       "realised_before_cents": cents_of(before.realised), "realised_after_cents": cents_of(after.realised),
                       "account_realised_before_cents": cents_of(rb), "account_realised_after_cents": cents_of(ra),
                       "lots_created": 0, "lots_written": 0,
                       "note": "No lot or disposal is written: they are rebuilt at the next recompute, which relieves the lots you matched first and the method's lots for the rest."},
            "checks": _checks(p, before, after, rb, ra)}


# ── match ───────────────────────────────────────────────────────────────────────────────────────────────────────────────

def _v_match(a: Dict[str, Any]) -> Dict[str, Any]:
    only(a, ("activity_id", "lot_activity_id", "lot_opened_on", "units", "ack"), "sale_match")
    out: Dict[str, Any] = {"activity_id": text(a.get("activity_id"), 80, "activity_id"), "lot_activity_id": text(a.get("lot_activity_id"), 80, "lot_activity_id")}
    if a.get("units") not in (None, ""):
        out["units"] = _units(a["units"])
    if a.get("lot_opened_on") not in (None, ""):
        try:
            out["lot_opened_on"] = date.fromisoformat(str(a["lot_opened_on"]))
        except ValueError:
            raise OpError("lot_opened_on is a day, for example 2026-03-05") from None
    ack = a.get("ack") or []
    if not isinstance(ack, list) or not all(isinstance(x, str) and len(x) <= 30 for x in ack) or len(ack) > 20:
        raise OpError("ack is the list of warning codes shown on the sheet")
    out["ack"] = sorted(set(ack))
    return out


async def _p_match(ctx: BooksCtx, person: str, a: Dict[str, Any]) -> Prepared:
    _no_agent(ctx)
    p = await _plan(ctx, person, a)
    rev = digest(_rev(p), p.sale.id, str(p.units))
    if p.mine is not None and p.mine.live:
        if p.mine.units == p.units or a.get("units") is None:
            return Prepared(rev, "These are already matched for that many units: nothing changes.")
        raise StaleRequest("these are already matched for another number of units: undo that match first, then match again")
    before, after, rb, ra = _replay(p)
    _unusable(after)
    _no_collateral(p)
    return Prepared(rev, f"Match {_fmt(p.units)} units of this sale to that purchase. Realised gain of the sale {money(cents_of(before.realised))} -> "
                         f"{money(cents_of(after.realised))} {p.sale.currency}. The rest of the sale keeps following your cost-basis method.")


def _rev(p: Plan) -> str:
    """Everything the sheet's numbers depend on: the account's effective activities and EVERY match of the account (any of them moves the gains)."""
    live = {a.id for a in effective(p.acts)}
    return digest(sorted(live), [[m.id, m.state, str(m.units)] for m in p.matches])


async def _e_match(ctx: BooksCtx, person: str, a: Dict[str, Any]) -> str:
    _no_agent(ctx)
    p = await _plan(ctx, person, a)
    if p.mine is not None and p.mine.live:
        if a.get("units") is not None and p.mine.units != a["units"]:
            raise StaleRequest("these are already matched for another number of units: undo that match first, then match again")
        return "Already matched: nothing changed."
    if not a.get("rev"):
        raise OpError("confirm the sheet first: ask for the preview and send its revision back")
    need_rev(a, digest(_rev(p), p.sale.id, str(p.units)))
    before, after, rb, ra = _replay(p)
    _unusable(after)
    _no_collateral(p)
    _need_ack(_checks(p, before, after, rb, ra), a)
    ps = await _ps(ctx)
    try:
        await ps.match_lot(person, LotMatch(0, person, p.acct.account_id, p.root, p.lot_root, p.opened_on, p.units, p.sale.day),
                           p.sale.quantity, p.lot_initial)
    except OverMatched as e:
        raise StaleRequest(str(e)) from None
    return "The match is saved: the next recompute relieves that purchase's units first. Undo it to go back to the cost-basis method."


# ── unmatch ─────────────────────────────────────────────────────────────────────────────────────────────────────────────

def _v_unmatch(a: Dict[str, Any]) -> Dict[str, Any]:
    only(a, ("match_id",), "sale_unmatch")
    try:
        return {"match_id": int(a.get("match_id"))}
    except (TypeError, ValueError):
        raise OpError("match_id is the number of a match") from None


async def _find(ps, person: str, match_id: int) -> Optional[LotMatch]:
    return next((m for m in await ps.lot_matches(person) if m.id == match_id), None)


async def _undo_ok(ctx: BooksCtx, person: str, m: LotMatch) -> None:
    """Taking a match away frees units for other sales' default picks: refuse when that leaves another sale's match unusable."""
    try:
        ps, _root, _sale, acct, acts, cfg = await _load(ctx, person, m.sell_root)
    except OpError:
        return                                                  # the sale was removed meanwhile: only the row is undone
    live = [x for x in await ps.lot_matches(person, acct.account_id) if x.live]
    if _broken(acts, cfg, [x for x in live if x.id != m.id]) - _broken(acts, cfg, live):
        raise OpError("another sale's match depends on this one: undo or change that match first")


async def _p_unmatch(ctx: BooksCtx, person: str, a: Dict[str, Any]) -> Prepared:
    _no_agent(ctx)
    ps = await _ps(ctx)
    m = await _find(ps, person, a["match_id"])
    if m is None:
        raise StaleRequest("that match does not exist")
    rev = digest(m.id, m.state, str(m.units))
    if not m.live:
        return Prepared(rev, "That match is not in force any more: nothing changes.")
    await _undo_ok(ctx, person, m)
    return Prepared(rev, f"Remove the match of {_fmt(m.units)} units: the sale goes back to relieving lots by your cost-basis method at the next recompute.")


async def _e_unmatch(ctx: BooksCtx, person: str, a: Dict[str, Any]) -> str:
    _no_agent(ctx)
    ps = await _ps(ctx)
    m = await _find(ps, person, a["match_id"])
    if m is None:
        raise StaleRequest("that match does not exist")
    if not m.live:
        return "Already undone: nothing changed."
    need_rev(a, digest(m.id, m.state, str(m.units)))
    await _undo_ok(ctx, person, m)
    await ps.undo_match(person, m.id)
    return "The match is removed: the sale goes back to your cost-basis method."


for _op in (Op("sale_match", _v_match, _p_match, _e_match), Op("sale_unmatch", _v_unmatch, _p_unmatch, _e_unmatch)):
    registry.register_op(_op)
registry.SHEETS["sale_match"] = sheet


# ── the read side ───────────────────────────────────────────────────────────────────────────────────────────────────────

async def matches_view(ctx: BooksCtx, person: str) -> Dict[str, Any]:
    """The person's sales with the lots each relieved, by hand or by the method, and the live matches. One replay per account."""
    ps = await _ps(ctx)
    sales: List[Dict[str, Any]] = []
    for acct in await ps.accounts(person):
        acts = await ps.activities(person, [acct.account_id])
        if not any(a.type == ActivityType.SELL for a in acts):
            continue
        cfg = EngineConfig(base_currency=acct.base_currency.upper(), cost_method=acct.cost_basis_method)
        ms = await ps.lot_matches(person, acct.account_id)
        out = outcomes(acts, cfg, ms)
        for root, o in sorted(out.items(), key=lambda kv: (kv[1].day, kv[0]), reverse=True):
            sales.append({"activity_id": root, "account_id": acct.account_id, "day": o.day.isoformat(), "units": _fmt(o.quantity), "currency": o.currency,
                          "method": o.method, "realised_cents": cents_of(o.realised), "cost_cents": cents_of(o.cost), "proceeds_cents": cents_of(o.proceeds),
                          "pieces": [_piece(x) for x in o.pieces], "unusable_match": MATCH_UNUSABLE in o.issues,
                          "matches": [{"id": m.id, "lot_activity_id": m.lot_root, "opened_on": m.lot_opened_on.isoformat(), "units": _fmt(m.units),
                                       "state": m.state, "decided_at": m.decided_at} for m in ms if m.sell_root == root]})
    return {"sales": sales[:200],
            "basis": "By default a sale relieves purchase lots by your account's cost-basis method (FIFO unless the account says otherwise). You may name the "
                     "lot a number of its units come from, a part of the sale or all of it; the method relieves the rest. Realised gain is proceeds minus the cost "
                     "of the lots relieved, in the security's currency, and follows no tax rule. The agent can only propose a match: you confirm it on a sheet "
                     "that shows both gains. Undo restores the default."}
