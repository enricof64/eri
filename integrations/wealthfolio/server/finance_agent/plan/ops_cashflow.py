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
from datetime import date
from typing import Any, Dict, Optional

from . import cashflow_match, registry, store_roles  # noqa: F401  (registers the `roles` store)
from .cashflow_period import ROLES
from .opsbase import Ctx, Op, OpError, Prepared, StaleRequest
from .store_roles import RoleRow, Schedule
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


# ── roles ───────────────────────────────────────────────────────────────────

def v_role_set(a):
    a = _base(dict(a), ("account", "role"))
    if a.get("role") not in ROLES:
        raise OpError("role is one of " + ", ".join(ROLES))
    return {"account": _account(a), "role": a["role"]}


async def p_role_set(ctx: Ctx, person: str, a: Dict[str, Any]) -> Prepared:
    acc, _ = await _scope(ctx, person, a["account"])
    cur = next((r for r in await (await ctx.get("roles")).roles(person) if r.account_id == a["account"]), None)
    now = cur.role if cur else "none"
    name = acc.name or "this account"
    return Prepared(_rev(a["account"], now), f"{name}: {now} -> {a['role']}. {a['role'].replace('_', ' ').capitalize()}: {MEANING[a['role']]}. "
                    "Only the way your numbers read this account changes; no transaction and no balance is touched, and you can change it back.")


async def e_role_set(ctx: Ctx, person: str, a: Dict[str, Any]) -> str:
    st = await ctx.get("roles")
    await _scope(ctx, person, a["account"])
    cur = next((r for r in await st.roles(person) if r.account_id == a["account"]), None)
    if cur is not None and cur.role == a["role"] and cur.origin == "person":
        return "That role is already set."
    if a.get("rev") and a["rev"] != _rev(a["account"], cur.role if cur else "none"):
        raise StaleRequest("the account's role changed")
    await st.set_role(person, RoleRow(a["account"], a["role"], "person", None))
    await _audit(ctx, person, f"role_set:{a['role']}")
    return f"Done: the role is {a['role'].replace('_', ' ')}."


def v_role_clear(a):
    return {"account": _account(_base(dict(a), ("account",)))}


async def p_role_clear(ctx: Ctx, person: str, a: Dict[str, Any]) -> Prepared:
    acc, _ = await _scope(ctx, person, a["account"])
    cur = next((r for r in await (await ctx.get("roles")).roles(person) if r.account_id == a["account"]), None)
    return Prepared(_rev(a["account"], cur.role if cur else "none"),
                    f"{acc.name or 'This account'}: remove the role ({cur.role if cur else 'none'}). Your numbers read it as before roles existed.")


async def e_role_clear(ctx: Ctx, person: str, a: Dict[str, Any]) -> str:
    st = await ctx.get("roles")
    await _scope(ctx, person, a["account"])
    cur = next((r for r in await st.roles(person) if r.account_id == a["account"]), None)
    if cur is None:
        return "There was no role to remove."
    if a.get("rev") and a["rev"] != _rev(a["account"], cur.role):
        raise StaleRequest("the account's role changed")
    await st.clear_role(person, a["account"])
    await _audit(ctx, person, "role_clear")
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


for _op in (Op("role_set", v_role_set, p_role_set, e_role_set), Op("role_clear", v_role_clear, p_role_clear, e_role_clear),
            Op("income_confirm", v_income_confirm, p_income_confirm, e_income_confirm), Op("income_clear", v_income_clear, p_income_clear, e_income_clear)):
    registry.register_op(_op)
