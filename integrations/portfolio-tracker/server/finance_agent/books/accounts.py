# SPDX-License-Identifier: MPL-2.0
"""Slice A, accounts: create a manual account, rename it, change its kind and flags, archive and restore it (never delete: facts cascade).

A JOINT account is declared by the operator (SPEC 917, `view/writes.py`): nothing here creates, edits or archives one. `currency` never changes.
Every op is idempotent and audited by name only (no value in the audit line)."""
from __future__ import annotations

import hashlib
from typing import Any, Dict

from ..native.model import StoredAccount
from ..plan import types as PT
from ..plan.opsbase import Op, OpError, Prepared, StaleRequest
from . import registry
from .ctx import BooksCtx
from .util import digest, need_rev, only, text
from .store_a import PgSecurity  # noqa: F401  registers the store

NEW_KINDS = ("bank", "savings", "cash", "other", "loan", "investment")
EDIT_KINDS = ("bank", "savings", "cash", "other")          # a feed or portfolio account never changes into another family of account
_CCY = __import__("re").compile(r"^[A-Za-z]{3}$")


def _acc_id(person: str, name: str, kind: str, currency: str) -> str:
    return "acc-" + hashlib.sha1(f"{person}|{name.lower()}|{kind}|{currency.upper()}".encode()).hexdigest()[:12]


async def _mine(ctx: BooksCtx, person: str, account_id: str) -> StoredAccount:
    nat = await ctx.get("native")
    a = next((x for x in await nat.accounts(person) if x.id == account_id and x.person == person), None)
    if a is None:
        raise OpError("that account was not found")             # somebody else's id is just as unknown
    return a


def _joint(a: StoredAccount) -> bool:
    return a.tipo == "cointestato"


def _flags_rev(a: StoredAccount, flags: Any) -> str:
    return digest(a.id, a.name, a.kind, a.active, flags) if not a.institution else digest(a.id, a.name, a.kind, a.active, flags, a.institution)


# ── create ──────────────────────────────────────────────────────────────────────────────────────────────────────────────

def _v_create(a: Dict[str, Any]) -> Dict[str, Any]:
    only(a, ("name", "kind", "currency", "balance"), "account_create")
    kind = str(a.get("kind") or "bank")
    if kind not in NEW_KINDS:
        raise OpError("kind is one of " + ", ".join(NEW_KINDS))
    ccy = str(a.get("currency") or "EUR").strip().upper()
    if not _CCY.match(ccy):
        raise OpError("currency is three letters")
    out: Dict[str, Any] = {"name": text(a.get("name"), 60, "name"), "kind": kind, "currency": ccy}
    if a.get("balance") is not None:
        if isinstance(a["balance"], bool) or not isinstance(a["balance"], (int, str)):
            raise OpError("balance is a number written as text, for example \"120.50\"")
        try:
            from decimal import Decimal
            out["balance"] = str(Decimal(str(a["balance"])).quantize(Decimal("0.01")))
        except Exception:  # noqa: BLE001
            raise OpError("balance is a number written as text, for example \"120.50\"") from None
    return out


async def _p_create(ctx: BooksCtx, person: str, a: Dict[str, Any]) -> Prepared:
    nat = await ctx.get("native")
    aid = _acc_id(person, a["name"], a["kind"], a["currency"])
    if a["kind"] == "investment":
        from ..native.portfolio.store import portfolio_enabled
        if not portfolio_enabled():
            raise OpError("investment accounts need the native portfolio, which is not enabled on this server")
    exists = any(x.id == aid for x in await nat.accounts(person))
    return Prepared(digest(aid, exists), f"Add the account «{a['name']}» ({a['kind']}, {a['currency']}). It has no bank feed: its movements "
                    "come from statement files." if not exists else "That account is already there: nothing changes.")


def new_account(person: str, a: Dict[str, Any]) -> StoredAccount:
    """The account `account_create` stores for arguments already checked by `_v_create` (the operator CLI builds its loans the same way)."""
    bal = float(a["balance"]) if a.get("balance") is not None else None
    return StoredAccount(id=_acc_id(person, a["name"], a["kind"], a["currency"]), person=person, name=a["name"], kind=a["kind"],
                         currency=a["currency"], tipo="personale", titolari=(person,), manual=True, balance=bal)


async def _e_create(ctx: BooksCtx, person: str, a: Dict[str, Any]) -> str:
    nat = await ctx.get("native")
    acc = new_account(person, a)
    aid = acc.id
    if any(x.id == aid for x in await nat.accounts(person)):
        return "That account is already there: nothing changed."
    await nat.save_account(acc)
    if a["kind"] == "investment":
        from ..native.portfolio.store import PortfolioAccount
        ps = await ctx.get("portfolio")
        await ps.save_account(PortfolioAccount(account_id=aid, person=person, base_currency=a["currency"]))
    return "The account is added."


# ── update ──────────────────────────────────────────────────────────────────────────────────────────────────────────────

def _v_update(a: Dict[str, Any]) -> Dict[str, Any]:
    only(a, ("account_id", "name", "kind", "is_card", "liquidity_role", "institution"), "account_update")
    out: Dict[str, Any] = {"account_id": text(a.get("account_id"), 100, "account_id")}
    if "name" in a:
        out["name"] = text(a["name"], 60, "name")
    if "institution" in a:
        out["institution"] = text(a["institution"], 60, "institution", empty=True)
    if "kind" in a:
        if a["kind"] not in EDIT_KINDS:
            raise OpError("kind is one of " + ", ".join(EDIT_KINDS))
        out["kind"] = a["kind"]
    if "is_card" in a:
        if not isinstance(a["is_card"], bool):
            raise OpError("is_card is true or false")
        out["is_card"] = a["is_card"]
    if "liquidity_role" in a:
        if a["liquidity_role"] not in PT.LIQUIDITY + ("",):
            raise OpError("liquidity_role is one of " + ", ".join(PT.LIQUIDITY) + " (or empty for the default of the kind)")
        out["liquidity_role"] = a["liquidity_role"]
    if len(out) == 1:
        raise OpError("nothing to change")
    return out


async def _state(ctx: BooksCtx, person: str, a: StoredAccount):
    st = await ctx.get("security")
    return (await st.account_flags(person)).get(a.id, (False, ""))


async def _p_update(ctx: BooksCtx, person: str, a: Dict[str, Any]) -> Prepared:
    acc = await _mine(ctx, person, a["account_id"])
    if _joint(acc):
        raise OpError("a joint account is changed by the operator, not from here")
    if "kind" in a and acc.kind not in EDIT_KINDS + ("loan",) and a["kind"] != acc.kind:
        raise OpError("this account's kind is fixed by what it holds")
    return Prepared(_flags_rev(acc, await _state(ctx, person, acc)), "Change the account's " + ", ".join(
        k.replace("_", " ") for k in a if k not in ("account_id", "rev")) + ". Its movements are not touched.")


async def _e_update(ctx: BooksCtx, person: str, a: Dict[str, Any]) -> str:
    from dataclasses import replace
    acc = await _mine(ctx, person, a["account_id"])
    if _joint(acc):
        raise OpError("a joint account is changed by the operator, not from here")
    flags = await _state(ctx, person, acc)
    new = replace(acc, name=a.get("name", acc.name), kind=a.get("kind", acc.kind) if acc.kind in EDIT_KINDS else acc.kind,
                  institution=a.get("institution", acc.institution))
    if "kind" in a and acc.kind not in EDIT_KINDS and a["kind"] != acc.kind:
        raise OpError("this account's kind is fixed by what it holds")
    want = (a.get("is_card", flags[0]), a.get("liquidity_role", flags[1]))
    if (new.name, new.kind, new.institution) == (acc.name, acc.kind, acc.institution) and want == flags:
        return "It was already like that."
    need_rev(a, _flags_rev(acc, flags))
    if (new.name, new.kind, new.institution) != (acc.name, acc.kind, acc.institution):
        await (await ctx.get("native")).save_account(new)
    if want != flags:
        if not await (await ctx.get("security")).set_flags(person, acc.id, a.get("is_card"), a.get("liquidity_role")):
            raise OpError("that account was not found")
    return "The account is updated."


# ── archive / restore ───────────────────────────────────────────────────────────────────────────────────────────────────

def _v_one(a: Dict[str, Any]) -> Dict[str, Any]:
    only(a, ("account_id",), "account")
    return {"account_id": text(a.get("account_id"), 100, "account_id")}


async def _in_live_link(ctx: BooksCtx, person: str, account_id: str) -> bool:
    links = await ctx.get("links")
    for l in await links.links(person, ("auto", "confirmed")):
        if account_id in (l.out_account, l.in_account, l.counterpart_account):
            return True
    sec = await ctx.get("security")
    return any(account_id in (l.broker_account, l.out_account) for l in await sec.links(person, ("confirmed",)))


async def _p_archive(ctx: BooksCtx, person: str, a: Dict[str, Any]) -> Prepared:
    acc = await _mine(ctx, person, a["account_id"])
    if _joint(acc):
        raise OpError("a joint account is archived by the operator, not from here")
    if acc.active and await _in_live_link(ctx, person, acc.id):
        raise StaleRequest("the account is in a linked transfer or purchase: unlink it first")
    return Prepared(_flags_rev(acc, ()), "Archive the account: it leaves your net worth and the lists, its history stays, and you can restore it."
                    if acc.active else "That account is already archived: nothing changes.")


async def _e_set_active(ctx: BooksCtx, person: str, a: Dict[str, Any], active: bool) -> str:
    from dataclasses import replace
    acc = await _mine(ctx, person, a["account_id"])
    if _joint(acc):
        raise OpError("a joint account is changed by the operator, not from here")
    if acc.active == active:
        return "It was already like that."
    if not active and await _in_live_link(ctx, person, acc.id):
        raise StaleRequest("the account is in a linked transfer or purchase: unlink it first")
    need_rev(a, _flags_rev(acc, ()))
    await (await ctx.get("native")).save_account(replace(acc, active=active))
    return "The account is restored." if active else "The account is archived."


async def _e_archive(ctx, person, a):
    return await _e_set_active(ctx, person, a, False)


async def _e_restore(ctx, person, a):
    return await _e_set_active(ctx, person, a, True)


async def _p_restore(ctx: BooksCtx, person: str, a: Dict[str, Any]) -> Prepared:
    acc = await _mine(ctx, person, a["account_id"])
    if _joint(acc):
        raise OpError("a joint account is changed by the operator, not from here")
    return Prepared(_flags_rev(acc, ()), "Restore the account: it counts again in your net worth and the lists." if not acc.active
                    else "That account is not archived: nothing changes.")


for _op in (Op("account_create", _v_create, _p_create, _e_create), Op("account_update", _v_update, _p_update, _e_update),
            Op("account_archive", _v_one, _p_archive, _e_archive), Op("account_restore", _v_one, _p_restore, _e_restore)):
    registry.register_op(_op)
