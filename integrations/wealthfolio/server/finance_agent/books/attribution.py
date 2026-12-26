# SPDX-License-Identifier: MPL-2.0
"""Slice C, attribution of joint-account spending (docs/dev/eri-finance-settings.md section 3.4).

The operator's scope file declares a joint account and its holders (SPEC 917). Who counts what of its spending depends on the counterpart:

* **agreed** (the other holder is a Brain user): a BILATERAL split in basis points, proposed by one holder, accepted by every other, visible to all its
  parties as the agreed percentage. A change is a NEW proposal; the old value holds until it is accepted (the state machine of the shared-ownership
  design: proposed, accepted, declined, revoked, superseded). The agreement is the SPEC 920 spirit made per-account and per-category.
* **private** (the counterpart is not on this server, `Joint.external`): the author's OWN percentage; no consent flow, nothing is ever sent or shown to
  anybody else. The rest belongs to the external holder.
* default (neither): an equal share among the holders, derived from their number, never stored (50% for two).

Resolution of the shares of a movement of account A, category C, on day D: the accepted agreement of (A, C) valid on D, else of (A, all), else the
person's private row (external only), else the default. The parts of one movement are cut by the LARGEST-REMAINDER rule over the holders in a fixed
order, so they always add up to the movement, for any number of holders and either sign, and every holder computes the same parts: two holders'
views of one account add up to the account. Money is integer cents, shares are integer basis points. Dated rows, never edited in place."""
from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation
from fractions import Fraction
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

from ..native.store import StoreError
from ..plan.opsbase import Op, OpError, Prepared, StaleRequest
from . import registry
from .ctx import BooksCtx, Joint
from .store_c import Agreement, AttributionStore, Param, PgAttribution, frac  # noqa: F401  registers the store
from .util import need_rev, only, text

EXT = "~external"                     # the key of the external holder's share (never a person)
BP = 10000
MAX_AHEAD_DAYS = 366


# ── the maths ───────────────────────────────────────────────────────────────────────────────────────────────────────────

def order_of(j: Joint) -> List[str]:
    return sorted(j.holders) + ([EXT] if j.external else [])


def split(cents: int, shares_bp: Mapping[str, int], order: Sequence[str]) -> Dict[str, int]:
    """Cut `cents` by the shares with the LARGEST-REMAINDER rule (ties to the earlier holder in `order`): the parts add up to `cents` exactly,
    for either sign; a holder with a 0 share never gets a cent. Exact integers, no float."""
    total = abs(cents)
    q = {p: total * shares_bp.get(p, 0) // BP for p in order}
    rem = {p: total * shares_bp.get(p, 0) % BP for p in order}
    left = total - sum(q.values())
    for p in sorted((p for p in order if shares_bp.get(p, 0) > 0), key=lambda p: (-rem[p], order.index(p)))[:left]:
        q[p] += 1
    sign = -1 if cents < 0 else 1
    return {p: sign * v for p, v in q.items()}


def _equal(order: Sequence[str]) -> Dict[str, int]:
    n = len(order)
    base, extra = divmod(BP, n)
    return {p: base + (1 if i < extra else 0) for i, p in enumerate(order)}


def bp_of(percent: Any) -> int:
    """Basis points of a percentage written as text or an exact fraction; at most two decimals."""
    f = percent if isinstance(percent, Fraction) else Fraction(str(percent))
    return int(f * 100)


class Resolver:
    """Everything one person needs to attribute their movements: their joint accounts, their agreements and their private rows."""

    def __init__(self, person: str, joint: Mapping[str, Joint], agreements: Sequence[Agreement] = (), private: Sequence[Param] = ()):
        self.person, self.joint, self.agreements, self.private = person, dict(joint), list(agreements), list(private)

    def shares(self, account: str, category: str, day: date) -> Tuple[Dict[str, int], str]:
        j = self.joint[account]
        order = order_of(j)
        for cat in ([category] if category else []) + [""]:
            hit = next((a for a in self.agreements if a.account_id == account and a.category.lower() == cat.lower() and a.covers(day)
                        and set(a.parts) <= set(j.holders)), None)
            if hit is not None:
                sh = dict(hit.parts)
                if j.external and sum(sh.values()) < BP:
                    sh[EXT] = BP - sum(sh.values())
                if sum(sh.values()) == BP:
                    return sh, "agreed"
        if j.external and len(j.holders) == 1:
            for cat in ([category] if category else []) + [""]:
                hit = next((r for r in self.private if r.account_id == account and r.category.lower() == cat.lower() and r.covers(day)), None)
                if hit is not None:
                    return {self.person: bp_of(hit.percent), EXT: BP - bp_of(hit.percent)}, "private"
        return _equal(order), "default"

    def mine(self, account: str, category: str, day: date, cents: int) -> int:
        sh, _ = self.shares(account, category, day)
        return split(cents, sh, order_of(self.joint[account]))[self.person]

    def my_percent(self, account: str, category: str, day: date) -> Tuple[Fraction, str]:
        sh, src = self.shares(account, category, day)
        return Fraction(sh.get(self.person, 0), 100), src


def apply_plan(txs: Sequence[Any], r: Resolver) -> List[Any]:
    """`PlanTx` list with `cents` replaced by the person's part on the joint accounts they hold; ids, dates, categories untouched."""
    out = []
    for t in txs:
        if t.account in r.joint and r.joint[t.account].n >= 2:
            c = r.mine(t.account, t.category, t.day, t.cents)
            t = t if c == t.cents else replace(t, cents=c)
        out.append(t)
    return out


def apply_cashflow(txs: Sequence[Any], r: Resolver) -> List[Any]:
    """The same for `cashflow.Tx` (float `amount`): the person's part, to the cent."""
    out = []
    for t in txs:
        if t.account in r.joint and r.joint[t.account].n >= 2:
            cents = int(round(t.amount * 100))
            c = r.mine(t.account, t.categoria, t.date, cents)
            t = t if c == cents else replace(t, amount=c / 100.0)
        out.append(t)
    return out


# ── validation helpers ──────────────────────────────────────────────────────────────────────────────────────────────────

def _percent(v: Any) -> Fraction:
    if isinstance(v, bool) or not isinstance(v, (str, int)):
        raise OpError("percent is a number from 0 to 100 written as text, for example \"60\" or \"33.33\"")
    try:
        d = Decimal(str(v).strip())
    except InvalidOperation:
        raise OpError("percent is a number from 0 to 100 written as text, for example \"60\" or \"33.33\"") from None
    if not d.is_finite() or d < 0 or d > 100 or d != d.quantize(Decimal("0.01")):
        raise OpError("percent is from 0 to 100 with at most two decimals")
    return Fraction(d)


def _day(v: Any) -> Optional[date]:
    if v in (None, ""):
        return None
    try:
        return date.fromisoformat(str(v))
    except ValueError:
        raise OpError("valid_from is a day written YYYY-MM-DD") from None


def _cat(a: Dict[str, Any]) -> str:
    return text(a.get("category"), 60, "category") if a.get("category") else ""


def _today(ctx: BooksCtx) -> date:
    if ctx.today is not None:
        return ctx.today
    from ..view import routes as R
    return R._A().oggi()


def _from(ctx: BooksCtx, a: Dict[str, Any]) -> date:
    today = _today(ctx)
    d = date.fromisoformat(a["valid_from"]) if a.get("valid_from") else today
    if d < today.replace(day=1):
        raise OpError("a change cannot reach back before the first day of this month: closed months keep the percentage they had")
    if d > today + timedelta(days=MAX_AHEAD_DAYS):
        raise OpError("a change can be scheduled one year ahead at most")
    return d


async def _joint(ctx: BooksCtx, person: str, account_id: str) -> Joint:
    """The joint account's holders, when the PERSON is one of them. Anything else is just as unknown (404 semantics)."""
    j = (await ctx.joint(person)).get(account_id)
    if j is None:
        raise OpError("that account was not found among your joint accounts")
    return j


def _canon(rows: Sequence[Any], category: str) -> str:
    return next((r.category for r in rows if r.category.lower() == category.lower()), category)


def _show(bp: int) -> str:
    return f"{bp / 100:g}%"


# ── agreed: the bilateral split ─────────────────────────────────────────────────────────────────────────────────────────

def _v_propose(a: Dict[str, Any]) -> Dict[str, Any]:
    only(a, ("account_id", "percent", "parts", "category", "valid_from"), "attribution_propose")
    out: Dict[str, Any] = {"account_id": text(a.get("account_id"), 100, "account_id"), "category": _cat(a)}
    if (a.get("percent") is None) == (a.get("parts") is None):
        raise OpError("give your own percent, or the parts of every holder")
    if a.get("percent") is not None:
        out["percent"] = format(float(_percent(a["percent"])), "g")
    else:
        if not isinstance(a["parts"], dict) or not 2 <= len(a["parts"]) <= 8:
            raise OpError("parts is {holder: percent} for every Brain holder")
        out["parts"] = {text(k, 100, "holder"): format(float(_percent(v)), "g") for k, v in a["parts"].items()}
    d = _day(a.get("valid_from"))
    if d is not None:
        out["valid_from"] = d.isoformat()
    return out


def _parts(me: str, j: Joint, a: Dict[str, Any]) -> Dict[str, int]:
    """The parts (basis points) of the proposal, checked: exactly the Brain holders, summing to 100% (less than 100% only for an external remainder)."""
    if len(j.holders) < 2:
        raise OpError("the other holder is not on this server: set your own percentage instead (attribution_set)")
    if a.get("percent") is not None:
        if len(j.holders) != 2 or j.external:
            raise OpError("this account has more holders: give the parts of every holder")
        mine = bp_of(Fraction(a["percent"]))
        other = next(h for h in j.holders if h != me)
        return {me: mine, other: BP - mine}
    parts = {k: bp_of(Fraction(v)) for k, v in a["parts"].items()}
    if set(parts) != set(j.holders):
        raise OpError("parts must name every holder of the account, and only them")
    tot = sum(parts.values())
    if tot > BP or (tot < BP and not j.external):
        raise OpError("the parts of the holders must add up to 100%" + (" (or less, the rest being the external holder's)" if j.external else ""))
    return parts


def _fmt(parts: Mapping[str, int]) -> str:
    return ", ".join(f"{p} {_show(v)}" for p, v in sorted(parts.items()))


async def _p_propose(ctx: BooksCtx, person: str, a: Dict[str, Any]) -> Prepared:
    j = await _joint(ctx, person, a["account_id"])
    parts = _parts(person, j, a)
    d = _from(ctx, a)
    st = await ctx.get("attribution")
    where = f" for «{a['category']}»" if a["category"] else ""
    same = next((x for x in await st.agreements(person, a["account_id"]) if x.category.lower() == a["category"].lower() and x.parts == parts
                 and x.state in ("proposed", "accepted") and x.valid_to is None), None)
    if same is not None:
        return Prepared(await st.rev(person, a["account_id"]), "That split is already proposed or agreed: nothing changes.")
    others = ", ".join(sorted(set(j.holders) - {person}))
    return Prepared(await st.rev(person, a["account_id"]), f"Propose this split{where} from {d.isoformat()}: {_fmt(parts)}. It takes effect only when {others} accepts; "
                    "until then the current value keeps holding. Both of you see the agreed percentage; nobody else does.")


async def _e_propose(ctx: BooksCtx, person: str, a: Dict[str, Any]) -> str:
    j = await _joint(ctx, person, a["account_id"])
    parts = _parts(person, j, a)
    d = _from(ctx, a)
    st = await ctx.get("attribution")
    rows = await st.agreements(person, a["account_id"])
    cat = _canon(rows, a["category"])
    if any(x.category.lower() == cat.lower() and x.parts == parts and x.state in ("proposed", "accepted") and x.valid_to is None for x in rows):
        return "That split is already proposed or agreed: nothing changed."
    need_rev(a, await st.rev(person, a["account_id"]))
    await st.propose(person, a["account_id"], cat, parts, d)
    return "Your proposal is sent: it applies when the other holder accepts."


def _v_respond(a: Dict[str, Any]) -> Dict[str, Any]:
    only(a, ("agreement_id", "accept"), "attribution_respond")
    if isinstance(a.get("agreement_id"), bool) or not isinstance(a.get("agreement_id"), int) or not isinstance(a.get("accept"), bool):
        raise OpError("agreement_id is the number of a proposal and accept is true or false")
    return {"agreement_id": a["agreement_id"], "accept": a["accept"]}


async def _mine_ag(ctx: BooksCtx, person: str, agreement_id: int) -> Agreement:
    st = await ctx.get("attribution")
    ag = next((x for x in await st.agreements(person) if x.id == agreement_id), None)
    if ag is None:
        raise StaleRequest("that proposal does not exist")                       # not a party: just as unknown
    return ag


async def _p_respond(ctx: BooksCtx, person: str, a: Dict[str, Any]) -> Prepared:
    ag = await _mine_ag(ctx, person, a["agreement_id"])
    st = await ctx.get("attribution")
    if ag.proposed_by == person:
        raise OpError("you proposed it: you accepted by proposing, the other holder answers")
    if ag.state != "proposed":
        return Prepared(await st.rev(person, ag.account_id), f"That proposal is already {ag.state}: nothing changes.")
    verb = "Accept" if a["accept"] else "Decline"
    return Prepared(await st.rev(person, ag.account_id), f"{verb} the split {_fmt(ag.parts)}"
                    + (f" from {ag.valid_from.isoformat()}: it becomes the agreed percentage for both of you." if a["accept"] else ": the current value keeps holding."))


async def _e_respond(ctx: BooksCtx, person: str, a: Dict[str, Any]) -> str:
    ag = await _mine_ag(ctx, person, a["agreement_id"])
    st = await ctx.get("attribution")
    if ag.proposed_by == person:
        raise OpError("you proposed it: you accepted by proposing, the other holder answers")
    if ag.state != "proposed" or person in ag.accepted_by:
        return f"Already answered ({ag.state}): nothing changed."
    need_rev(a, await st.rev(person, ag.account_id))
    new = await st.respond(person, ag.id, a["accept"], _today(ctx))
    return {"accepted": "The split is agreed: it applies to both of you.", "declined": "Declined: the current value keeps holding."}.get(new.state, "Accepted: waiting for the other holders.")


def _v_revoke(a: Dict[str, Any]) -> Dict[str, Any]:
    only(a, ("agreement_id", "valid_from"), "attribution_revoke")
    if isinstance(a.get("agreement_id"), bool) or not isinstance(a.get("agreement_id"), int):
        raise OpError("agreement_id is the number of an agreement")
    out = {"agreement_id": a["agreement_id"]}
    d = _day(a.get("valid_from"))
    if d is not None:
        out["valid_from"] = d.isoformat()
    return out


async def _p_revoke(ctx: BooksCtx, person: str, a: Dict[str, Any]) -> Prepared:
    ag = await _mine_ag(ctx, person, a["agreement_id"])
    st = await ctx.get("attribution")
    d = _from(ctx, a)
    if not (ag.state == "accepted" and ag.valid_to is None):
        return Prepared(await st.rev(person, ag.account_id), "That agreement is not in force: nothing changes.")
    return Prepared(await st.rev(person, ag.account_id), f"End the agreed split from {d.isoformat()}: either of you can; the account goes back to an equal share "
                    "(the past keeps what was agreed).")


async def _e_revoke(ctx: BooksCtx, person: str, a: Dict[str, Any]) -> str:
    ag = await _mine_ag(ctx, person, a["agreement_id"])
    st = await ctx.get("attribution")
    d = _from(ctx, a)
    if not (ag.state == "accepted" and ag.valid_to is None):
        return "That agreement is not in force: nothing changed."
    need_rev(a, await st.rev(person, ag.account_id))
    await st.revoke(person, ag.id, d)
    return "The agreed split is ended: an equal share applies from that day."


# ── private: the author's own percentage, external counterpart only ────────────────────────────────────────────────────

def _v_set(a: Dict[str, Any]) -> Dict[str, Any]:
    only(a, ("account_id", "percent", "category", "valid_from"), "attribution_set")
    out: Dict[str, Any] = {"account_id": text(a.get("account_id"), 100, "account_id"), "percent": format(float(_percent(a.get("percent"))), "g"), "category": _cat(a)}
    d = _day(a.get("valid_from"))
    if d is not None:
        out["valid_from"] = d.isoformat()
    return out


def _v_reset(a: Dict[str, Any]) -> Dict[str, Any]:
    only(a, ("account_id", "category", "valid_from"), "attribution_reset")
    out: Dict[str, Any] = {"account_id": text(a.get("account_id"), 100, "account_id"), "category": _cat(a)}
    d = _day(a.get("valid_from"))
    if d is not None:
        out["valid_from"] = d.isoformat()
    return out


async def _private_only(ctx: BooksCtx, person: str, account_id: str) -> Joint:
    j = await _joint(ctx, person, account_id)
    if len(j.holders) > 1 or not j.external:
        raise OpError("the other holder is on this server: this is an agreed split, propose it (attribution_propose) and they accept it")
    return j


async def _p_set(ctx: BooksCtx, person: str, a: Dict[str, Any]) -> Prepared:
    j = await _private_only(ctx, person, a["account_id"])
    d = _from(ctx, a)
    st = await ctx.get("attribution")
    r = Resolver(person, {a["account_id"]: j}, await st.agreements(person, a["account_id"]), await st.rows(person, a["account_id"]))
    cur, src = r.my_percent(a["account_id"], a["category"], d)
    new = _percent(a["percent"])
    where = f" for «{a['category']}»" if a["category"] else ""
    if cur == new and src == "private":
        return Prepared(await st.rev(person, a["account_id"]), "That is already your percentage: nothing changes.")
    return Prepared(await st.rev(person, a["account_id"]), f"From {d.isoformat()} you count {float(new):g}% of the spending on this joint account{where} "
                    f"(now {float(cur):g}%). This is YOUR private percentage: the other holder is not on this server, nothing is sent or shown to anybody.")


async def _e_set(ctx: BooksCtx, person: str, a: Dict[str, Any]) -> str:
    await _private_only(ctx, person, a["account_id"])
    d = _from(ctx, a)
    st = await ctx.get("attribution")
    new = _percent(a["percent"])
    rows = await st.rows(person, a["account_id"])
    openr = next((r for r in rows if r.category.lower() == a["category"].lower() and r.valid_to is None), None)
    if openr is not None and openr.percent == new and openr.valid_from <= d:
        return "That is already your percentage: nothing changed."
    need_rev(a, await st.rev(person, a["account_id"]))
    try:
        await st.set(person, a["account_id"], _canon(rows, a["category"]), new, d)
    except StoreError as e:
        if "before" in str(e):
            raise OpError("a change cannot start before the one it follows: pick a later day") from None
        raise
    return "Your percentage is saved."


async def _p_reset(ctx: BooksCtx, person: str, a: Dict[str, Any]) -> Prepared:
    j = await _private_only(ctx, person, a["account_id"])
    d = _from(ctx, a)
    st = await ctx.get("attribution")
    if not any(r.category.lower() == a["category"].lower() and r.valid_to is None for r in await st.rows(person, a["account_id"])):
        return Prepared(await st.rev(person, a["account_id"]), "You are already on the default share: nothing changes.")
    return Prepared(await st.rev(person, a["account_id"]), f"From {d.isoformat()} go back to the default: an equal share between you and the other holder.")


async def _e_reset(ctx: BooksCtx, person: str, a: Dict[str, Any]) -> str:
    await _private_only(ctx, person, a["account_id"])
    d = _from(ctx, a)
    st = await ctx.get("attribution")
    if not any(r.category.lower() == a["category"].lower() and r.valid_to is None for r in await st.rows(person, a["account_id"])):
        return "You are already on the default share: nothing changed."
    need_rev(a, await st.rev(person, a["account_id"]))
    await st.reset(person, a["account_id"], _canon(await st.rows(person, a["account_id"]), a["category"]), d)
    return "You are back on the default share."


for _op in (Op("attribution_propose", _v_propose, _p_propose, _e_propose), Op("attribution_respond", _v_respond, _p_respond, _e_respond),
            Op("attribution_revoke", _v_revoke, _p_revoke, _e_revoke), Op("attribution_set", _v_set, _p_set, _e_set),
            Op("attribution_reset", _v_reset, _p_reset, _e_reset)):
    registry.register_op(_op)


# ── the read ────────────────────────────────────────────────────────────────────────────────────────────────────────────

async def resolver_for(ctx: BooksCtx, person: str) -> Optional[Resolver]:
    j = await ctx.joint(person)
    if not j:
        return None
    st = await ctx.get("attribution")
    return Resolver(person, j, await st.agreements(person), await st.rows(person))


async def attribution_view(ctx: BooksCtx, person: str) -> Dict[str, Any]:
    """The caller's own joint accounts. Agreements are shown to the PARTIES (the holders see the agreed percentage); private rows are the caller's
    alone; nothing of anybody else's private choices, and no stranger sees anything."""
    r = await resolver_for(ctx, person)
    today = _today(ctx)
    names: Dict[str, str] = {}
    try:
        names = {a.id: a.name for a in await (await ctx.get("native")).accounts(person)}
    except Exception:  # noqa: BLE001 - the names are a convenience (the wrapper has no native store)
        names = {}
    out = []
    for aid, j in sorted((r.joint if r else {}).items()):
        pct, src = r.my_percent(aid, "", today)
        agreed_mode = len(j.holders) > 1
        ags = [x for x in r.agreements if x.account_id == aid]
        out.append({"account_id": aid, "name": names.get(aid, aid), "holders": j.n, "external_holder": j.external,
                    "mode": "agreed" if agreed_mode else "private", "default_percent": float(Fraction(_equal(order_of(j))[person], 100)),
                    "now": {"percent": float(pct), "source": src},
                    "agreements": [{"id": x.id, "category": x.category or None, "state": x.state, "proposed_by_me": x.proposed_by == person,
                                    "i_accepted": person in x.accepted_by, "waiting_for": list(x.waiting_for),
                                    "parts": [{"person": p, "percent": v / 100} for p, v in sorted(x.parts.items())],
                                    "external_percent": (BP - sum(x.parts.values())) / 100 if j.external else 0,
                                    "valid_from": x.valid_from.isoformat(), "valid_to": x.valid_to.isoformat() if x.valid_to else None} for x in ags],
                    "private_rows": [] if agreed_mode else [{"category": p.category or None, "percent": float(p.percent), "valid_from": p.valid_from.isoformat(),
                                                           "valid_to": p.valid_to.isoformat() if p.valid_to else None} for p in r.private if p.account_id == aid]})
    return {"accounts": out, "applies_to_readings": ctx.attribution_in_budgets(),
            "basis": "With another Brain user the split is AGREED: proposed by one of you, accepted by the other, visible to both. With a holder who is not "
                     "on this server the percentage is PRIVATE to you. The default is an equal share among the holders. It changes what you see (budget, "
                     "cash flow, categories, Sankey, affordability), never what you owe each other."}


async def apply_for(request: Any, person: str, txs: List[Any], kind: str = "plan") -> List[Any]:
    """The hook of every reading of the person's own spending, only while `FINANCE_BOOKS_ATTRIBUTION` is on. `kind` is `plan` (PlanTx) or `cash`
    (cashflow.Tx). A store that is down leaves the numbers as they were (never a broken screen)."""
    from . import flags
    if not flags.attribution():
        return txs
    ctx = BooksCtx(request=request)
    try:
        r = await resolver_for(ctx, person)
    except StoreError:
        return txs
    if r is None:
        return txs
    return apply_plan(txs, r) if kind == "plan" else apply_cashflow(txs, r)


async def scale_balances(request: Any, person: str, balances: Dict[str, Optional[int]], today: date) -> Dict[str, Optional[int]]:
    """Cash on a joint account counted at the person's share of it (affordability pairs spending and cash: both are theirs)."""
    from . import flags
    if not flags.attribution():
        return balances
    try:
        r = await resolver_for(BooksCtx(request=request), person)
    except StoreError:
        return balances
    if r is None:
        return balances
    out = dict(balances)
    for aid, c in balances.items():
        if c is not None and aid in r.joint and r.joint[aid].n >= 2:
            sh, _ = r.shares(aid, "", today)
            out[aid] = int(round(Fraction(c) * sh.get(person, 0) / BP))
    return out


async def household_attr(request: Any, person: str):
    """The person's part of one movement of a joint account, for the household-share line of the cash-flow plan: `attr(tx) -> (signed cents, source)` or None for an
    account that is not joint. None as a whole (the caller keeps the assumed 50%) while `FINANCE_BOOKS_ATTRIBUTION` is off, with no joint account, or with the store down."""
    from . import flags
    if not flags.attribution():
        return None
    try:
        r = await resolver_for(BooksCtx(request=request), person)
    except StoreError:
        return None
    if r is None:
        return None

    def attr(t: Any):
        j = r.joint.get(t.account)
        if j is None or j.n < 2:
            return None
        return r.mine(t.account, t.category, t.day, t.cents), r.shares(t.account, t.category, t.day)[1]
    return attr
