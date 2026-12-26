# SPDX-License-Identifier: MPL-2.0
"""The approved writes of the cash-flow setup (docs/dev/eri-finance-cashflow.md 3.9, 4.3, CF1): `role_set`, `role_clear`, `income_confirm`,
`income_clear`. Each is an `opsbase.Op`: `validate` (safe sentences), `prepare` (current revision + a preview of what changes), `execute`
(idempotent; a moved revision is `StaleRequest`). A suggestion is NEVER applied by itself: these are the person's confirmation, audited,
reversible with the inverse op. They write an overlay (`finance.account_role`, `finance.income_schedule`) and never a transaction or
`finance.account` (the stored `liquidity_role` stays as it is)."""
from __future__ import annotations

import hashlib
import json
import re
from datetime import date, timedelta
from typing import Any, Dict, Optional

from . import store_credit_mark  # noqa: F401  (registers the `credit_mark` store)
from . import cashflow_alerts, cashflow_match, cashflow_occurrence, cashflow_pairs, cashflow_recurring, cashflow_reserves, ops_transfers as OT, registry, store_alert, store_occ, store_reserve, store_roles, store_subs, transfers as T  # noqa: F401  (register the `roles`, `subs`, `occ`, `reserve`, `alert` and `links` stores)
from .cashflow_period import ROLES
from .opsbase import Ctx, Op, OpError, Prepared, StaleRequest
from .types import Link
from .store_roles import RoleRow, Schedule
from .store_subs import Item
from .store_occ import Decision
from .types import to_plan_txs

_ID = re.compile(r"^[A-Za-z0-9_.:\-]{1,64}$")
_SID = re.compile(r"^[0-9a-f]{12}$")
HISTORY_DAYS = 400

MEANING = {"income": "its credits define your pay period and it counts in your spendable cash",
           "spending": "it counts in your spendable cash",
           "shared_household": "only your share reaches your own numbers",
           "side_activity": "it stays out of your spendable cash and has its own books",
           "savings": "it counts as a reserve, not as spendable cash",
           "other": "it stays out of your numbers unless you mark it spendable"}


def _rev(*parts: Any) -> str:
    return hashlib.sha1(json.dumps(parts, sort_keys=True, default=str).encode()).hexdigest()[:16]


def _base(a: Dict[str, Any], allowed: tuple) -> Dict[str, Any]:
    extra = set(a) - set(allowed) - {"rev"}
    if extra:
        raise OpError("unknown fields: " + ", ".join(sorted(extra))[:100])
    return a


def _account(a: Dict[str, Any]) -> str:
    v = a.get("account")
    if not isinstance(v, str) or not _ID.match(v):
        raise OpError("give the account")
    return v


def _stream(a: Dict[str, Any]) -> str:
    v = a.get("stream")
    if not isinstance(v, str) or not _SID.match(v):
        raise OpError("give the income stream")
    return v


async def _audit(ctx: Ctx, person: str, action: str) -> None:
    await (await ctx.get("settings")).audit(ctx.actor, person, action)


def _today(ctx: Ctx) -> date:
    t = getattr(ctx, "today", None)
    return t() if callable(t) else (t or date.today())


async def _scope(ctx: Ctx, person: str, account: str):
    accts = await ctx.accounts(person)
    if account not in accts:
        raise OpError("that account is not one of yours")
    return accts[account], accts


# ── roles (an account may carry several: CF1b, 24.5) ─────────────────────────────────────────────────────────

def _want(a: Dict[str, Any]) -> list:
    """The role SET the person asks for: `roles: [...]`, or the old `role: x` (a one-element set). It REPLACES the account's tags."""
    if "roles" in a and "role" in a:
        raise OpError("give role or roles, not both")
    got = a.get("roles") if "roles" in a else [a.get("role")]
    if not isinstance(got, list) or not 1 <= len(got) <= len(ROLES) or any(r not in ROLES for r in got) or len(set(got)) != len(got):
        raise OpError("role is one of " + ", ".join(ROLES) + "; roles is a list of them, each once")
    return sorted(got, key=ROLES.index)


def v_role_set(a):
    a = _base(dict(a), ("account", "role", "roles"))
    return {"account": _account(a), "roles": _want(a)}


def _show(roles) -> str:
    return "+".join(roles) if roles else "none"


async def _now(ctx: Ctx, person: str, account: str):
    return [r for r in await (await ctx.get("roles")).roles(person) if r.account_id == account]


def _sorted(rows) -> list:
    return sorted((r.role for r in rows), key=ROLES.index)


async def p_role_set(ctx: Ctx, person: str, a: Dict[str, Any]) -> Prepared:
    acc, _ = await _scope(ctx, person, a["account"])
    now = _sorted(await _now(ctx, person, a["account"]))
    name = acc.name or "this account"
    what = "; ".join(f"{r.replace('_', ' ').capitalize()}: {MEANING[r]}" for r in a["roles"])
    more = " With several roles the account counts in every pool of its roles and the most cautious cash class wins." if len(a["roles"]) > 1 else ""
    return Prepared(_rev(a["account"], now), f"{name}: {_show(now)} -> {_show(a['roles'])}. {what}.{more} "
                    "Only the way your numbers read this account changes; no transaction and no balance is touched, and you can change it back.")


async def e_role_set(ctx: Ctx, person: str, a: Dict[str, Any]) -> str:
    st = await ctx.get("roles")
    await _scope(ctx, person, a["account"])
    rows = await _now(ctx, person, a["account"])
    now = _sorted(rows)
    if now == a["roles"] and all(r.origin == "person" for r in rows):
        return "That role is already set." if len(a["roles"]) == 1 else "Those roles are already set."
    if a.get("rev") and a["rev"] != _rev(a["account"], now):
        raise StaleRequest("the account's role changed")
    keep = {r.role: r for r in rows}
    await st.replace_roles(person, a["account"], [RoleRow(a["account"], r, "person", None, keep[r].activity_id if r in keep else None) for r in a["roles"]])
    await _audit(ctx, person, f"role_set:{'+'.join(a['roles'])}")
    return f"Done: the role is {_show(a['roles']).replace('_', ' ')}." if len(a["roles"]) == 1 else f"Done: the roles are {' and '.join(r.replace('_', ' ') for r in a['roles'])}."


def v_role_clear(a):
    a = _base(dict(a), ("account", "role"))
    out = {"account": _account(a)}
    if "role" in a:
        if a["role"] not in ROLES:
            raise OpError("role is one of " + ", ".join(ROLES))
        out["role"] = a["role"]
    return out


async def p_role_clear(ctx: Ctx, person: str, a: Dict[str, Any]) -> Prepared:
    acc, _ = await _scope(ctx, person, a["account"])
    now = _sorted(await _now(ctx, person, a["account"]))
    gone = [a["role"]] if "role" in a else now
    return Prepared(_rev(a["account"], now), f"{acc.name or 'This account'}: remove the role ({_show([r for r in gone if r in now])}). "
                    "Your numbers read it as before roles existed." if "role" not in a or len(now) <= 1 else
                    f"{acc.name or 'This account'}: remove the role {a['role']} and keep the others ({_show([r for r in now if r != a['role']])}).")


async def e_role_clear(ctx: Ctx, person: str, a: Dict[str, Any]) -> str:
    st = await ctx.get("roles")
    await _scope(ctx, person, a["account"])
    now = _sorted(await _now(ctx, person, a["account"]))
    if not now or ("role" in a and a["role"] not in now):
        return "There was no role to remove."
    if a.get("rev") and a["rev"] != _rev(a["account"], now):
        raise StaleRequest("the account's role changed")
    await st.clear_role(person, a["account"], a.get("role"))
    await _audit(ctx, person, f"role_clear:{a['role']}" if "role" in a else "role_clear")
    return "Done: the role is removed."


# ── income schedule ─────────────────────────────────────────────────────────

async def _detected(ctx: Ctx, person: str, stream: str):
    rows = to_plan_txs(await ctx.txs(person, HISTORY_DAYS))
    accts = await ctx.accounts(person)
    res = await cashflow_match.pay_period(rows, list(accts.values()), _today(ctx))
    s = next((x for x in res["streams"] if x["id"] == stream), None)
    if s is None:
        raise OpError("that income stream is not found any more")
    return s, accts


def v_income_confirm(a):
    return {"stream": _stream(_base(dict(a), ("stream",)))}


async def p_income_confirm(ctx: Ctx, person: str, a: Dict[str, Any]) -> Prepared:
    s, accts = await _detected(ctx, person, a["stream"])
    cur = next((x for x in await (await ctx.get("roles")).schedules(person) if x.stream_id == a["stream"]), None)
    name = accts[s["account"]].name if s["account"] in accts else "an account"
    rule = s["rule"].replace("_", " ")
    return Prepared(_rev(a["stream"], cur.is_primary if cur else None),
                    f"Use the {rule} credits arriving on {name} (about {s['median_cents'] / 100:.2f}, seen {s['n']} times) to define your pay period. "
                    "The period then runs from the last credit to the next one expected; other incomes do not move it.")


async def e_income_confirm(ctx: Ctx, person: str, a: Dict[str, Any]) -> str:
    st = await ctx.get("roles")
    cur = next((x for x in await st.schedules(person) if x.stream_id == a["stream"]), None)
    if cur is not None and cur.is_primary and cur.origin == "person":
        return "That income already defines your pay period."
    if a.get("rev") and a["rev"] != _rev(a["stream"], cur.is_primary if cur else None):
        raise StaleRequest("the income choice changed")
    s, _ = await _detected(ctx, person, a["stream"])
    await st.set_schedule(person, Schedule(a["stream"], s["account"], s["rule"], s["anchor"], int(s["jitter_days"]), int(s["confidence_bp"]), True, "person"))
    await _audit(ctx, person, "income_confirm")
    return "Done: this income defines your pay period."


def v_income_clear(a):
    return {"stream": _stream(_base(dict(a), ("stream",)))}


async def p_income_clear(ctx: Ctx, person: str, a: Dict[str, Any]) -> Prepared:
    cur = next((x for x in await (await ctx.get("roles")).schedules(person) if x.stream_id == a["stream"]), None)
    if cur is None:
        raise OpError("that income was not confirmed")
    return Prepared(_rev(a["stream"], cur.is_primary), "Forget your choice: the pay period goes back to the detected income.")


async def e_income_clear(ctx: Ctx, person: str, a: Dict[str, Any]) -> str:
    st = await ctx.get("roles")
    cur = next((x for x in await st.schedules(person) if x.stream_id == a["stream"]), None)
    if cur is None:
        return "That income was not confirmed."
    if a.get("rev") and a["rev"] != _rev(a["stream"], cur.is_primary):
        raise StaleRequest("the income choice changed")
    await st.clear_schedule(person, a["stream"])
    await _audit(ctx, person, "income_clear")
    return "Done: your choice is forgotten."


# ── annual and irregular recurring costs (CF2): accept, ignore, edit a detected candidate ────────────────

RECURRING_ACTIONS = ("accept", "ignore", "edit")


def v_recurring_set(a):
    a = _base(dict(a), ("sid", "action", "label", "amount_cents", "month", "day"))
    out: Dict[str, Any] = {"sid": _stream(dict(a, stream=a.get("sid"))), "action": a.get("action")}
    if out["action"] not in RECURRING_ACTIONS:
        raise OpError("action is one of " + ", ".join(RECURRING_ACTIONS))
    if out["action"] != "edit" and set(a) - {"sid", "action"}:
        raise OpError("only an edit takes a label, an amount, a month or a day")
    if "label" in a:
        if not isinstance(a["label"], str) or not 1 <= len(a["label"].strip()) <= 60:
            raise OpError("the label is 1 to 60 characters")
        out["label"] = a["label"].strip()
    for k, lo, hi in (("amount_cents", 1, 100_000_000), ("month", 1, 12), ("day", 1, 31)):
        if k in a:
            if isinstance(a[k], bool) or not isinstance(a[k], int) or not lo <= a[k] <= hi:
                raise OpError(f"{k} is a whole number from {lo} to {hi}")
            out[k] = a[k]
    if out["action"] == "edit" and len(out) == 2:
        raise OpError("an edit changes the label, the amount, the month or the day")
    return out


async def _candidate(ctx: Ctx, person: str, sid: str):
    store = await ctx.get("subs")
    rows = to_plan_txs(await ctx.txs(person, cashflow_recurring.HISTORY_DAYS))
    info = await cashflow_recurring.merchant_info(store, person, rows)
    res = await cashflow_match.recurring(rows, _today(ctx), info, {"irregular": True})
    c = next((x for x in res["streams"] + res["irregular"] if x["sid"] == sid), None)
    if c is None:
        raise OpError("that recurring cost is not found any more")
    return store, c


def _cur(c: Dict[str, Any]) -> int:
    return int(c.get("planned_cents", c.get("annualised_cents", 0)))


async def p_recurring_set(ctx: Ctx, person: str, a: Dict[str, Any]) -> Prepared:
    store, c = await _candidate(ctx, person, a["sid"])
    cur = next((i for i in await store.items(person) if i.sid == a["sid"]), None)
    what = {"accept": "Accept", "ignore": "Ignore", "edit": "Accept with your changes:"}[a["action"]]
    cadence = "irregular cost" if c["cadence"] == "irregular" else f"{c['cadence']} cost"
    return Prepared(_rev(a["sid"], cur.state if cur else "", cur.flags if cur else None),
                    f"{what} the {cadence} «{c['display']}». It is listed and planned from now on; no reserve is created and no number you see today changes "
                    "until you set a reserve up. Nothing is changed at the merchant or the bank." if a["action"] != "ignore" else
                    f"Ignore the {cadence} «{c['display']}»: it is not offered again unless its amount or its month changes a lot.")


async def e_recurring_set(ctx: Ctx, person: str, a: Dict[str, Any]) -> str:
    from dataclasses import replace
    store, c = await _candidate(ctx, person, a["sid"])
    cur = next((i for i in await store.items(person) if i.sid == a["sid"]), None)
    if a.get("rev") and a["rev"] != _rev(a["sid"], cur.state if cur else "", cur.flags if cur else None):
        raise StaleRequest("the recurring cost changed")
    base = Item(c["sid"], person, c["key"], c["account"], c["cadence"], "out", "candidate", "", {}, "detected", int(c.get("merchant_id", 0)),
                round(c.get("last_amount_cents", _cur(c)) / 100, 2), c["first_seen"], c["last_seen"], c.get("next_due") or "", c["confidence_bp"] / 10000)
    it = cur or base
    rng = c.get("range") or {}
    flags = {**it.flags, "drift": True, "planned_cents": _cur(c)}
    if rng:                                                       # the columns of 14.2 are written next to the flags, so a rollback loses nothing
        flags["range"] = {"low": rng["low_cents"], "expected": rng["expected_cents"], "high": rng["high_cents"]}
    seen = {"amount_cents": c.get("last_amount_cents", c.get("annualised_cents", 0)), "month": (c.get("season") or {}).get("month", int(c["last_seen"][5:7]))}
    cols = {"amount_low": rng.get("low_cents"), "amount_high": rng.get("high_cents"), "season_month": (c.get("season") or {}).get("month"),
            "season_day": (c.get("season") or {}).get("day"), "drift_bp": c.get("drift_bp"), "annualised": c.get("annualised_cents"), "kind_signal": c.get("kind") or ""}
    if a["action"] == "ignore":
        # only a flag: the item's own state is left as it is, so a subscription the strict detector also lists (same id) stays listed in B4
        new = replace(it, flags={**flags, "cf_ignored": seen})
    else:
        flags.pop("cf_ignored", None)
        if a["action"] == "edit":
            flags["edit"] = {k: a[k] for k in ("amount_cents", "month", "day") if k in a}
        ed = flags.get("edit") or {}                            # the person's values override the detector's everywhere, the columns included (also after a later accept)
        if ed.get("amount_cents"):
            if c["cadence"] == "irregular":
                cols["annualised"] = ed["amount_cents"]         # for an irregular cost the edited amount is the amount per YEAR
            else:
                cols["amount_low"], cols["amount_high"] = (ed["amount_cents"] * 85 + 50) // 100, (ed["amount_cents"] * 115 + 50) // 100
        if ed.get("month"):
            cols["season_month"] = ed["month"]
        if ed.get("day"):
            cols["season_day"] = ed["day"]
        new = replace(it, state="active", flags={**flags, **seen, "confirmed": True}, user_label=a.get("label", it.user_label), **cols)
    if cur is not None and (cur.state, cur.user_label, cur.flags) == (new.state, new.user_label, new.flags):
        return "It was already like that."
    await store.put_item(person, new)
    await _audit(ctx, person, f"recurring_set:{a['action']}")
    return {"accept": "Done: accepted.", "ignore": "Done: ignored.", "edit": "Done: accepted with your changes."}[a["action"]]


# ── occurrences of recurring items: mark paid, skip, confirm or refuse a suggested payment (CF3, 8.3, 8.4) ──────────────

OCCURRENCE_ACTIONS = ("mark_paid", "skip", "confirm", "reject", "undo")


def _day(v: Any, what: str) -> str:
    if isinstance(v, str) and len(v) == 10:
        try:
            return date.fromisoformat(v).isoformat()
        except ValueError:
            pass
    raise OpError(f"{what} is a date like 2027-01-31")


def v_occurrence_set(a):
    a = _base(dict(a), ("sid", "due", "action", "tx", "amount_cents", "paid_on"))
    out: Dict[str, Any] = {"sid": _stream(dict(a, stream=a.get("sid"))), "due": _day(a.get("due"), "due"), "action": a.get("action")}
    if out["action"] not in OCCURRENCE_ACTIONS:
        raise OpError("action is one of " + ", ".join(OCCURRENCE_ACTIONS))
    if out["action"] in ("confirm", "reject"):
        if not isinstance(a.get("tx"), str) or not _ID.match(a["tx"]):
            raise OpError("give the movement")
        out["tx"] = a["tx"]
    elif "tx" in a:
        raise OpError("only confirm and reject take a movement")
    if out["action"] == "mark_paid":
        if "amount_cents" in a:
            if isinstance(a["amount_cents"], bool) or not isinstance(a["amount_cents"], int) or not 1 <= a["amount_cents"] <= 100_000_000:
                raise OpError("amount_cents is a whole number from 1 to 100000000")
            out["amount_cents"] = a["amount_cents"]
        if "paid_on" in a:
            out["paid_on"] = _day(a["paid_on"], "paid_on")
    elif {"amount_cents", "paid_on"} & set(a):
        raise OpError("only mark_paid takes an amount or a date")
    return out


async def _occ_view(ctx: Ctx, person: str, a: Dict[str, Any]):
    items = await ctx.get("subs")
    occ = await ctx.get("occ")
    today = _today(ctx)
    rows = to_plan_txs(await ctx.txs(person, cashflow_occurrence.HISTORY_DAYS, force_pairs=True))
    got = await cashflow_occurrence.read(items, occ, person, rows, today)
    row = next((r for r in got["occurrences"] if r["sid"] == a["sid"] and r["due"] == a["due"]), None)
    if row is None:
        raise OpError("that is not an expected payment of an active recurring item")
    return occ, row, today


def _what(row: Dict[str, Any]) -> str:
    return f"{row['label'] or 'the payment'} due {row['due']} (about {row['expected']:.2f})"


async def p_occurrence_set(ctx: Ctx, person: str, a: Dict[str, Any]) -> Prepared:
    occ, row, _ = await _occ_view(ctx, person, a)
    due = date.fromisoformat(a["due"])
    rev = cashflow_occurrence.decision_rev(await occ.decisions(person), a["sid"], due)
    act = a["action"]
    if act in ("confirm", "reject") and row.get("tx") != a["tx"]:
        raise OpError("that movement is not the one proposed for this payment")
    if act == "confirm":
        msg = f"Confirm that the movement of {row['expected'] + row.get('delta', 0):.2f} is {_what(row)}: it counts as paid and the payment is not looked for again."
    elif act == "reject":
        msg = f"This movement is not {_what(row)}: it is not proposed again for this payment."
    elif act == "mark_paid":
        msg = (f"Mark {_what(row)} as paid by you: it stops being late. If the bank movement shows up it takes over automatically; with none after a week "
               "the payment comes back as late. Nothing is paid or changed at the bank.")
    elif act == "skip":
        msg = f"Skip {_what(row)} this time only: it is not expected and the item itself is untouched."
    else:
        msg = f"Forget what you decided for {_what(row)}: it goes back to what the bank movements say."
    return Prepared(rev, msg)


async def e_occurrence_set(ctx: Ctx, person: str, a: Dict[str, Any]) -> str:
    occ, row, today = await _occ_view(ctx, person, a)
    due = date.fromisoformat(a["due"])
    mine = [d for d in await occ.decisions(person) if (d.sid, d.due) == (a["sid"], due)]
    if a.get("rev") and a["rev"] != cashflow_occurrence.decision_rev(mine, a["sid"], due):
        raise StaleRequest("the payment changed")
    act = a["action"]
    by = OT._decider(ctx)
    if act == "undo":
        if not mine:
            return "There was nothing to forget."
        await occ.clear(person, a["sid"], due)
        await _audit(ctx, person, "occurrence_set:undo")
        return "Done: the payment goes back to what the bank movements say."
    if act in ("confirm", "reject"):
        if row.get("tx") != a["tx"]:
            raise StaleRequest("the proposed movement changed")
        dec = Decision(a["sid"], due, "confirmed" if act == "confirm" else "rejected", a["tx"], None, today, by)
    elif act == "skip":
        dec = Decision(a["sid"], due, "skipped", "", None, today, by)
    else:
        dec = Decision(a["sid"], due, "manual_paid", "", a.get("amount_cents"), today, by, date.fromisoformat(a["paid_on"]) if a.get("paid_on") else None)
    if any((d.decision, d.tx_id, d.amount_cents, d.decided_on, d.paid_on) == (dec.decision, dec.tx_id, dec.amount_cents, dec.decided_on, dec.paid_on) for d in mine):
        return "It was already like that."
    await occ.put(person, dec)
    await _audit(ctx, person, f"occurrence_set:{act}")
    return {"mark_paid": "Done: marked as paid by you.", "skip": "Done: skipped this time.", "confirm": "Done: the movement is the payment.",
            "reject": "Done: that movement is not proposed again."}[act]


registry.register_op(Op("occurrence_set", v_occurrence_set, p_occurrence_set, e_occurrence_set))


# ── reserves: switch one on for an accepted item, earmark part of a savings account for it (CF4, 6.1, 6.4) ──────────────

RESERVE_ACTIONS = ("set", "clear")


def v_reserve_set(a):
    a = _base(dict(a), ("sid", "action"))
    out = {"sid": _stream(dict(a, stream=a.get("sid"))), "action": a.get("action")}
    if out["action"] not in RESERVE_ACTIONS:
        raise OpError("action is set or clear")
    return out


async def _reserve_item(ctx: Ctx, person: str, sid: str):
    store = await ctx.get("subs")
    it = next((i for i in await store.items(person) if i.sid == sid), None)
    if it is None or it.state != "active":
        raise OpError("accept that recurring cost first: a reserve is never created from a candidate")
    return store, it


def _mode_of(it: Item) -> str:
    if it.cadence in cashflow_reserves.DATED:
        return "sinking"
    if it.cadence == "irregular":
        return "smoothed"
    raise OpError("a reserve is for a quarterly, semiannual or annual cost, or an irregular one")


async def p_reserve_set(ctx: Ctx, person: str, a: Dict[str, Any]) -> Prepared:
    _, it = await _reserve_item(ctx, person, a["sid"])
    rev = _rev(a["sid"], it.reserve_mode)
    name = it.user_label or "this cost"
    if a["action"] == "clear":
        return Prepared(rev, f"Stop setting money aside for {name}: the reserve and its earmarks are forgotten. Nothing is moved and no number changes.")
    mode = _mode_of(it)
    if mode == "sinking":
        due = cashflow_occurrence.next_due(it, _today(ctx))
        what = f"about {cashflow_reserves._planned(it) / 100:.2f}" + (f" before {due.isoformat()}" if due else "")
        return Prepared(rev, f"Plan a reserve for {name}: {what}, set aside a little each payday. It is a plan: the money stays where it is and no number you see changes until "
                             "the spendable amount uses it.")
    return Prepared(rev, f"Plan a monthly set-aside for {name} (irregular cost, about {cashflow_reserves._bucket_cents(it) / 100:.2f} a year). Together the irregular ones are "
                         "capped against your discretionary spending. Nothing is moved and no number you see changes.")


async def e_reserve_set(ctx: Ctx, person: str, a: Dict[str, Any]) -> str:
    from dataclasses import replace
    store, it = await _reserve_item(ctx, person, a["sid"])
    if a.get("rev") and a["rev"] != _rev(a["sid"], it.reserve_mode):
        raise StaleRequest("the reserve changed")
    want = "none" if a["action"] == "clear" else _mode_of(it)
    if it.reserve_mode == want:
        return "It was already like that."
    await store.put_item(person, replace(it, reserve_mode=want, flags={**it.flags, "reserve_mode": want}))
    if want == "none":
        res = await ctx.get("reserve")
        for e in [e for e in await res.earmarks(person) if e.sid == a["sid"]]:
            await res.set_earmark(person, store_reserve.Earmark(a["sid"], e.account_id, 0))
    await _audit(ctx, person, f"reserve_set:{a['action']}")
    return "Done: the reserve is planned." if want != "none" else "Done: the reserve is removed."


def v_earmark_set(a):
    a = _base(dict(a), ("sid", "account", "amount_cents"))
    out = {"sid": _stream(dict(a, stream=a.get("sid"))), "account": _account(a)}
    v = a.get("amount_cents")
    if isinstance(v, bool) or not isinstance(v, int) or not 0 <= v <= 100_000_000:
        raise OpError("amount_cents is a whole number from 0 (remove the earmark) to 100000000")
    out["amount_cents"] = v
    return out


async def _earmark_scope(ctx: Ctx, person: str, a: Dict[str, Any]):
    _, it = await _reserve_item(ctx, person, a["sid"])
    if it.reserve_mode != "sinking":
        raise OpError("only a dated reserve can be earmarked: set the reserve up first")
    acc, _ = await _scope(ctx, person, a["account"])
    if not any(r.role == "savings" for r in await _now(ctx, person, a["account"])):
        raise OpError("an earmark sits on one of your savings accounts: give the account the savings role first")
    return it, acc


async def _current(ctx: Ctx, person: str, a: Dict[str, Any]) -> int:
    return next((e.amount_cents for e in await (await ctx.get("reserve")).earmarks(person) if (e.sid, e.account_id) == (a["sid"], a["account"])), 0)


async def p_earmark_set(ctx: Ctx, person: str, a: Dict[str, Any]) -> Prepared:
    it, acc = await _earmark_scope(ctx, person, a)
    cur = await _current(ctx, person, a)
    name, where = it.user_label or "this reserve", acc.name or "this account"
    if a["amount_cents"] == 0:
        return Prepared(_rev(a["sid"], a["account"], cur), f"Remove the earmark of {where} for {name}: the reserve is virtual again. Nothing is moved.")
    return Prepared(_rev(a["sid"], a["account"], cur), f"Earmark {a['amount_cents'] / 100:.2f} of {where} for {name}: it counts as already set aside for that reserve and is never counted "
                    "as spendable cash. ERI moves no money: a standing order is yours to set up at the bank.")


async def e_earmark_set(ctx: Ctx, person: str, a: Dict[str, Any]) -> str:
    await _earmark_scope(ctx, person, a)
    cur = await _current(ctx, person, a)
    if a.get("rev") and a["rev"] != _rev(a["sid"], a["account"], cur):
        raise StaleRequest("the earmark changed")
    if cur == a["amount_cents"]:
        return "It was already like that."
    await (await ctx.get("reserve")).set_earmark(person, store_reserve.Earmark(a["sid"], a["account"], a["amount_cents"]))
    await _audit(ctx, person, "earmark_set" if a["amount_cents"] else "earmark_clear")
    return "Done: the earmark is set." if a["amount_cents"] else "Done: the earmark is removed."


for _op in (Op("reserve_set", v_reserve_set, p_reserve_set, e_reserve_set), Op("earmark_set", v_earmark_set, p_earmark_set, e_earmark_set)):
    registry.register_op(_op)


# ── own-to-own transfers: confirm or refuse a proposed pair (CF1b, 24.1) ─────────────────────────────────────

def _v_pair(a):
    return OT._pair(_base(dict(a), ("out_tx", "in_tx")))


async def _proposal(ctx: Ctx, person: str, a: Dict[str, str]):
    """(the pair's proposal, the answer): the pair must be one the matcher proposes, alone or among the options of a queue entry. Nothing is invented."""
    accts = await ctx.accounts(person)
    res = await cashflow_pairs.propose(await ctx.get("links"), await ctx.get("roles"), person, await ctx.txs(person, cashflow_pairs.HISTORY_DAYS, pairs=False), accts, _today(ctx))
    found = next((p for p in res["pairs"] if (p["out"], p["in"]) == (a["out_tx"], a["in_tx"])), None)
    if found is None:
        opt = next((o for q in res["queue"] for o in q["options"] if (o["out"], o["in"]) == (a["out_tx"], a["in_tx"])), None)
        if opt is None:
            return None, res
        found = {"kind": "internal", "days": opt["days"], "class": "internal"}
    return found, res


async def _stored(store, person: str, a: Dict[str, str]):
    return next((l for l in await store.links(person) if (l.out_tx, l.in_tx) == (a["out_tx"], a["in_tx"]) and l.live), None)


async def p_pair_confirm(ctx: Ctx, person: str, a: Dict[str, Any]) -> Prepared:
    store = await ctx.get("links")
    o, i, accts = await OT._pair_check(ctx, person, a)
    found = None
    if await _stored(store, person, a) is None:
        if {o.id, i.id} & await OT._live(store, person):
            raise StaleRequest("one of the movements is already in a transfer")
        found = (await _proposal(ctx, person, a))[0]
        if found is None:
            raise OpError("these two movements are not a pair ERI proposes: same amount, opposite signs, two of your accounts, a few days apart")
    flow = " It moves money between two of your pools, so it stays visible as a flow between them." if found and found.get("class") == "pool_flow" else ""
    return Prepared(await store.rev(person, txs=[a["out_tx"], a["in_tx"]]),
                    f"Pair the {OT._money(o.cents)} that left {accts[o.account].name or 'one of your accounts'} ({o.day.isoformat()}) with the {OT._money(i.cents)} that "
                    f"arrived in {accts[i.account].name or 'another one'} ({i.day.isoformat()}). {OT._effect(o, i)} Nothing at the bank changes.{flow}")


async def e_pair_confirm(ctx: Ctx, person: str, a: Dict[str, Any]) -> str:
    store = await ctx.get("links")
    if await _stored(store, person, a) is not None:
        return "Already paired: nothing changed."
    if a.get("rev") and a["rev"] != await store.rev(person, txs=[a["out_tx"], a["in_tx"]]):
        raise StaleRequest("the transfers changed since the request")
    o, i, accts = await OT._pair_check(ctx, person, a)
    if {o.id, i.id} & await OT._live(store, person):
        raise StaleRequest("one of the movements is already in a transfer")
    found, _ = await _proposal(ctx, person, a)
    if found is None:
        raise StaleRequest("these two movements are not a proposed pair any more")
    kind = found["kind"] if found["kind"] == "sweep" else T._kind(accts[o.account], accts[i.account], None)
    await store.save_link(person, Link(0, person, o.id, i.id, None, kind, "confirmed", 1.0, ("person", "cashflow_pair"), -o.cents, o.account, i.account,
                                       o.day, i.day, 0, None, 0, OT._decider(ctx)))
    await _audit(ctx, person, "pair_confirm")
    return "The two movements are paired: neither counts as spending or as income any more."


async def p_pair_clear(ctx: Ctx, person: str, a: Dict[str, Any]) -> Prepared:
    store = await ctx.get("links")
    rev = await store.rev(person, txs=[a["out_tx"], a["in_tx"]])
    if await _stored(store, person, a) is not None:
        return Prepared(rev, "Undo this pairing: both movements count again as ordinary spending and income. The pair is remembered and not proposed again.")
    if (await _proposal(ctx, person, a))[0] is None:
        raise OpError("there is no pairing to clear for these two movements")
    return Prepared(rev, "Refuse this proposed pairing: the two movements stay ordinary spending and income, and the pair is not proposed again.")


async def e_pair_clear(ctx: Ctx, person: str, a: Dict[str, Any]) -> str:
    store = await ctx.get("links")
    if a.get("rev") and a["rev"] != await store.rev(person, txs=[a["out_tx"], a["in_tx"]]):
        if any((l.out_tx, l.in_tx) == (a["out_tx"], a["in_tx"]) and l.status in ("rejected", "undone") for l in await store.links(person)):
            return "Already cleared: nothing changed."
        raise StaleRequest("the transfers changed since the request")
    live = await _stored(store, person, a)
    if live is not None:
        await store.set_status(person, live.id, "undone", OT._decider(ctx))
    else:
        o, i, accts = await OT._pair_check(ctx, person, a)
        if (await _proposal(ctx, person, a))[0] is None:
            raise StaleRequest("these two movements are not a proposed pair any more")
        await store.save_link(person, Link(0, person, o.id, i.id, None, "internal", "rejected", 0.0, ("person", "cashflow_pair"), -o.cents, o.account, i.account,
                                           o.day, i.day, 0, None, 0, OT._decider(ctx)))
    await _audit(ctx, person, "pair_clear")
    return "Done: the two movements count as ordinary spending and income, and the pair is not proposed again."


for _op in (Op("pair_confirm", _v_pair, p_pair_confirm, e_pair_confirm), Op("pair_clear", _v_pair, p_pair_clear, e_pair_clear)):
    registry.register_op(_op)

for _op in (Op("recurring_set", v_recurring_set, p_recurring_set, e_recurring_set), Op("role_set", v_role_set, p_role_set, e_role_set), Op("role_clear", v_role_clear, p_role_clear, e_role_clear),
            Op("income_confirm", v_income_confirm, p_income_confirm, e_income_confirm), Op("income_clear", v_income_clear, p_income_clear, e_income_clear)):
    registry.register_op(_op)


# ── trend alerts: silence one item for a while, or end the silence (CF7, 9.5) ────────────────────────────────

_ALERT_REF = re.compile(r"^(trend|reserve):[A-Za-z0-9@:_.-]{1,80}$")
MAX_SNOOZE_DAYS = 400


def v_alert_snooze(a):
    a = _base(dict(a), ("item", "until"))
    ref = a.get("item")
    if not isinstance(ref, str) or not _ALERT_REF.match(ref):
        raise OpError("give the item to silence (the reference the alert card carries)")
    until = a.get("until")
    if until is None:
        return {"item": ref, "until": None}
    try:
        d = date.fromisoformat(until)
    except (TypeError, ValueError):
        raise OpError("until is a date (YYYY-MM-DD), or empty to end the silence") from None
    return {"item": ref, "until": d.isoformat()}


async def _snooze_now(ctx: Ctx, person: str, ref: str):
    return next((r for r in await (await ctx.get("alert")).states(person) if r.item_ref == ref), None)


async def p_alert_snooze(ctx: Ctx, person: str, a: Dict[str, Any]) -> Prepared:
    cur = await _snooze_now(ctx, person, a["item"])
    rev = _rev(a["item"], cur.snoozed_until if cur else None)
    if a["until"] is None:
        return Prepared(rev, "End the silence of this alert: it speaks again by the usual rules. Nothing else changes.")
    if date.fromisoformat(a["until"]) > _today(ctx) + timedelta(days=MAX_SNOOZE_DAYS):
        raise OpError(f"the silence lasts at most {MAX_SNOOZE_DAYS} days")
    return Prepared(rev, f"Silence the notifications of this item until {a['until']}. It stays in your year view and its card is still shown; only the notification is held back. "
                         "No number changes.")


async def e_alert_snooze(ctx: Ctx, person: str, a: Dict[str, Any]) -> str:
    cur = await _snooze_now(ctx, person, a["item"])
    if a.get("rev") and a["rev"] != _rev(a["item"], cur.snoozed_until if cur else None):
        raise StaleRequest("the silence changed")
    until = None if a["until"] is None else date.fromisoformat(a["until"])
    if until is not None and until > _today(ctx) + timedelta(days=MAX_SNOOZE_DAYS):
        raise OpError(f"the silence lasts at most {MAX_SNOOZE_DAYS} days")
    if (cur.snoozed_until if cur else None) == until:
        return "It was already like that."
    await (await ctx.get("alert")).put(person, cashflow_alerts.snooze_row(cur, a["item"], until))
    await _audit(ctx, person, "alert_snooze" if until else "alert_unsnooze")
    return "Done: the notifications of this item are silent until that date." if until else "Done: the silence is over."


registry.register_op(Op("alert_snooze", v_alert_snooze, p_alert_snooze, e_alert_snooze))


# ── a large credit that waits for review: the person says what it is (income review) ─────────────────────────

_TXID = re.compile(r"^[0-9a-f]{12}$")
CREDIT_WORDS = {"income": "income (it counts in your income)", "loan": "a loan paid out (not income)", "sale_proceeds": "the proceeds of a sale (not income)",
                "own_money": "your own money moving in (not income)"}


def v_credit_mark(a):
    a = _base(dict(a), ("tx", "label"))
    tx, label = a.get("tx"), a.get("label")
    if not isinstance(tx, str) or not _TXID.match(tx):
        raise OpError("give the credit (the id the review list carries)")
    if label is not None and label not in CREDIT_WORDS:
        raise OpError("label is income, loan, sale_proceeds or own_money, or empty to take the mark back")
    return {"tx": tx, "label": label}


async def _mark_now(ctx: Ctx, person: str, tx: str):
    return (await (await ctx.get("credit_mark")).marks(person)).get(tx)


async def p_credit_mark(ctx: Ctx, person: str, a: Dict[str, Any]) -> Prepared:
    cur = await _mark_now(ctx, person, a["tx"])
    rev = _rev(a["tx"], cur)
    if a["label"] is None:
        return Prepared(rev, "Take the mark back: this credit waits for a review again if it is large. Nothing else changes.")
    return Prepared(rev, f"Mark this credit as {CREDIT_WORDS[a['label']]}. "
                         + ("It will count in your income, your savings rate and your best month." if a["label"] == "income"
                            else "It stays out of your income, your savings rate and your best month, and it is not spending either."))


async def e_credit_mark(ctx: Ctx, person: str, a: Dict[str, Any]) -> str:
    cur = await _mark_now(ctx, person, a["tx"])
    if a.get("rev") and a["rev"] != _rev(a["tx"], cur):
        raise StaleRequest("the mark changed")
    store = await ctx.get("credit_mark")
    if a["label"] is None:
        if cur is None:
            return "It was already like that."
        await store.clear(person, a["tx"])
        await _audit(ctx, person, "credit_unmark")
        return "Done: the mark is gone."
    if cur == a["label"]:
        return "It was already like that."
    await store.set(person, a["tx"], a["label"])
    await _audit(ctx, person, "credit_mark")
    return "Done: the credit is marked."


registry.register_op(Op("credit_mark", v_credit_mark, p_credit_mark, e_credit_mark))
