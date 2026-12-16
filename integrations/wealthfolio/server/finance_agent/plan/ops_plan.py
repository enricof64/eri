# SPDX-License-Identifier: MPL-2.0
"""The approved writes of `finance_plan_write` (SPEC 943.10, 943.11): limit_set, limit_archive, rollover_set, limits_apply_suggested,
plan_setting_set. Each is an `opsbase.Op`: `validate` (safe sentences), `prepare` (current revision + a preview of what changes and what
it does to the month's available), `execute` (idempotent: the state already in place answers «already», a moved revision is
`StaleRequest`, never applied blind). Every change is audited (`finance.audit`: who, what, no description) and reversible with the
inverse op (the preview states the old value; `limit_archive` takes `archived: false`)."""
from __future__ import annotations

import hashlib
import json
import re
from dataclasses import replace
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Any, Dict, List, Optional

from . import registry, store_env  # noqa: F401  (registers the store)
from .envelopes import KINDS, ROLLOVERS, EnvDef
from .envelopes import check_categories as _check
from .opsbase import Ctx, Op, OpError, Prepared, StaleRequest
from .pg import PgBase  # noqa: F401  (keeps the import graph explicit)
from .settings import PgSettings, clean

registry.register_store("settings", PgSettings)


def check_categories(defs, new):
    try:
        _check(defs, new)
    except ValueError as e:
        raise OpError(str(e)) from None
SETTING_KEYS = ("buffer_mode", "buffer_value", "afford_include_variable", "afford_include_reserve", "week_start")
_MONTH = re.compile(r"^\d{4}-(0[1-9]|1[0-2])$")
_ID = re.compile(r"^[A-Za-z0-9_.:\-]{1,40}$")
MAX_ITEMS = 20


def _text(v: Any, what: str, n: int = 60) -> str:
    s = re.sub(r"[\x00-\x1f\x7f]", " ", str(v or "")).strip()
    if not s or len(s) > n:
        raise OpError(f"{what} is a short text")
    return s


def money(v: Any, what: str) -> int:
    """Decimal string (at most 2 decimals, not negative) -> cents."""
    if isinstance(v, bool) or v is None:
        raise OpError(f"{what} must be a decimal amount")
    s = repr(v) if isinstance(v, float) else str(v).strip()
    if not re.fullmatch(r"\d{1,12}(\.\d{1,2})?", s):
        raise OpError(f"{what} must be a plain amount with at most 2 decimals, not negative")
    try:
        return int((Decimal(s) * 100).to_integral_value())
    except InvalidOperation:  # pragma: no cover
        raise OpError(f"{what} must be a decimal amount") from None


def fmt(c: Optional[int]) -> str:
    return "none" if c is None else f"{c / 100:.2f}"


def _rev(*parts: Any) -> str:
    return hashlib.sha1(json.dumps(parts, sort_keys=True, default=str).encode()).hexdigest()[:16]


def _base(a: Dict[str, Any], allowed: tuple) -> Dict[str, Any]:
    extra = set(a) - set(allowed) - {"rev"}
    if extra:
        raise OpError("unknown fields: " + ", ".join(sorted(extra))[:100])
    return a


async def _state(ctx: Ctx, person: str):
    st = await ctx.get("env")
    return st, await st.list(person, True), await st.overrides(person)


def _find(defs: List[EnvDef], a: Dict[str, Any]) -> Optional[EnvDef]:
    if a.get("id"):
        return next((d for d in defs if d.id == a["id"]), None)
    nm = a.get("name", "").lower()
    return next((d for d in defs if not d.archived and d.name.lower() == nm), None) if nm else None


def _today(ctx: Ctx) -> date:
    return getattr(ctx, "today", None) or date.today()


async def _audit(ctx: Ctx, person: str, action: str) -> None:
    await (await ctx.get("settings")).audit(ctx.actor, person, action)


def _cats(v: Any) -> tuple:
    if not isinstance(v, (list, tuple)) or not v or len(v) > 20:
        raise OpError("category_ids is a list of 1 to 20 categories")
    return tuple(dict.fromkeys(_text(c, "a category") for c in v))


# ── limit_set ───────────────────────────────────────────────────────────────

def v_limit_set(a):
    a = _base(dict(a), ("id", "name", "category_ids", "target", "kind", "protect", "month"))
    if not a.get("id") and not a.get("name"):
        raise OpError("give the limit's id or name")
    out: Dict[str, Any] = {"target": money(a.get("target"), "target")}
    if a.get("id"):
        if not _ID.match(str(a["id"])):
            raise OpError("id is not valid")
        out["id"] = str(a["id"])
    if a.get("name"):
        out["name"] = _text(a["name"], "name")
    if a.get("category_ids") is not None:
        out["category_ids"] = list(_cats(a["category_ids"]))
    if a.get("kind") is not None:
        if a["kind"] not in KINDS:
            raise OpError("kind is fixed or flexible")
        out["kind"] = a["kind"]
    if a.get("protect") is not None:
        if not isinstance(a["protect"], bool):
            raise OpError("protect is true or false")
        out["protect"] = a["protect"]
    if a.get("month") is not None:
        if not _MONTH.match(str(a["month"])):
            raise OpError("month is YYYY-MM")
        out["month"] = a["month"]
    if a.get("rev"):
        out["rev"] = str(a["rev"])
    return out


def _desired(cur: Optional[EnvDef], a: Dict[str, Any], defs: List[EnvDef]) -> EnvDef:
    if cur is None:
        if a.get("month"):
            raise OpError("a month-specific target needs an existing limit")
        if not a.get("category_ids") or not a.get("name"):
            raise OpError("a new limit needs a name and category_ids")
        new = EnvDef("", a["name"], tuple(a["category_ids"]), a["target"], a.get("kind", "flexible"), "none", None,
                     a.get("protect", False), len(defs))
    else:
        new = replace(cur, category_ids=tuple(a["category_ids"]) if "category_ids" in a else cur.category_ids,
                      kind=a.get("kind", cur.kind), protect=a.get("protect", cur.protect), archived=False,
                      target_cents=cur.target_cents if a.get("month") else a["target"])
    check_categories(defs, new)
    return new


async def p_limit_set(ctx, person, a):
    st, defs, ov = await _state(ctx, person)
    cur = _find(defs, a)
    new = _desired(cur, a, defs)
    rev = _rev([vars(d) for d in defs], ov)
    if cur is None:
        txt = f"New limit «{new.name}» of {fmt(new.target_cents)} per month on {', '.join(new.category_ids)}. It starts with the whole target available."
    elif a.get("month"):
        old = ov.get(cur.id, {}).get(a["month"], cur.target_cents)
        txt = f"Limit «{cur.name}» for {a['month']} only: {fmt(old)} -> {fmt(a['target'])}; its available that month changes by {(a['target'] - old) / 100:+.2f}."
    else:
        txt = (f"Limit «{cur.name}»: target {fmt(cur.target_cents)} -> {fmt(a['target'])} per month; its available this month changes by "
               f"{(a['target'] - cur.target_cents) / 100:+.2f}.")
    return Prepared(rev, txt)


async def e_limit_set(ctx, person, a):
    st, defs, ov = await _state(ctx, person)
    cur = _find(defs, a)
    new = _desired(cur, a, defs)
    if a.get("month"):
        if ov.get(cur.id, {}).get(a["month"]) == a["target"] and new == cur:
            return "Already in place."
    elif cur is not None and new == cur:
        return "Already in place."
    if a.get("rev") != _rev([vars(d) for d in defs], ov):
        raise StaleRequest("the limits changed since the request")
    saved = await st.save(person, new)
    if a.get("month"):
        await st.set_override(person, saved.id, a["month"], a["target"])
    await _audit(ctx, person, f"limit_set env={saved.id}" + (f" month={a['month']}" if a.get("month") else ""))
    return "The limit is saved."


# ── limit_archive ───────────────────────────────────────────────────────────

def v_limit_archive(a):
    a = _base(dict(a), ("id", "archived"))
    if not a.get("id") or not _ID.match(str(a["id"])):
        raise OpError("give the limit's id")
    arch = a.get("archived", True)
    if not isinstance(arch, bool):
        raise OpError("archived is true or false")
    return {"id": str(a["id"]), "archived": arch, **({"rev": str(a["rev"])} if a.get("rev") else {})}


async def p_limit_archive(ctx, person, a):
    st, defs, ov = await _state(ctx, person)
    cur = _find(defs, a)
    if cur is None:
        raise OpError("unknown limit")
    if not a["archived"]:
        check_categories(defs, replace(cur, archived=False))
    return Prepared(_rev([vars(d) for d in defs], ov),
                    f"Limit «{cur.name}» will be {'archived: it stops counting, its history stays' if a['archived'] else 'restored'}.")


async def e_limit_archive(ctx, person, a):
    st, defs, ov = await _state(ctx, person)
    cur = _find(defs, a)
    if cur is None:
        raise OpError("unknown limit")
    if cur.archived == a["archived"]:
        return "Already in place."
    if a.get("rev") != _rev([vars(d) for d in defs], ov):
        raise StaleRequest("the limits changed since the request")
    new = replace(cur, archived=a["archived"])
    check_categories(defs, new)
    await st.save(person, new)
    await _audit(ctx, person, f"limit_archive env={cur.id} archived={a['archived']}")
    return "The limit is archived." if a["archived"] else "The limit is restored."


# ── rollover_set ────────────────────────────────────────────────────────────

def v_rollover_set(a):
    a = _base(dict(a), ("id", "rollover", "cap_amount"))
    if not a.get("id") or not _ID.match(str(a["id"])):
        raise OpError("give the limit's id")
    if a.get("rollover") not in ROLLOVERS:
        raise OpError("rollover is none, carry or cap")
    out: Dict[str, Any] = {"id": str(a["id"]), "rollover": a["rollover"]}
    if a["rollover"] == "cap":
        out["cap_amount"] = money(a.get("cap_amount"), "cap_amount")
    elif a.get("cap_amount") not in (None, ""):
        raise OpError("cap_amount only goes with rollover cap")
    if a.get("rev"):
        out["rev"] = str(a["rev"])
    return out


async def p_rollover_set(ctx, person, a):
    st, defs, ov = await _state(ctx, person)
    cur = _find(defs, a)
    if cur is None:
        raise OpError("unknown limit")
    cap = f" (carry stops growing at {fmt(a['cap_amount'])})" if a["rollover"] == "cap" else ""
    return Prepared(_rev([vars(d) for d in defs], ov),
                    f"Limit «{cur.name}»: rollover {cur.rollover} -> {a['rollover']}{cap}. Past months are recomputed from the transactions; nothing is rewritten.")


async def e_rollover_set(ctx, person, a):
    st, defs, ov = await _state(ctx, person)
    cur = _find(defs, a)
    if cur is None:
        raise OpError("unknown limit")
    new = replace(cur, rollover=a["rollover"], cap_cents=a.get("cap_amount"))
    if new == cur:
        return "Already in place."
    if a.get("rev") != _rev([vars(d) for d in defs], ov):
        raise StaleRequest("the limits changed since the request")
    await st.save(person, new)
    await _audit(ctx, person, f"rollover_set env={cur.id} {a['rollover']}")
    return "The rollover is set."


# ── limits_apply_suggested ──────────────────────────────────────────────────

def v_apply(a):
    a = _base(dict(a), ("items",))
    it = a.get("items")
    if not isinstance(it, list) or not it or len(it) > MAX_ITEMS:
        raise OpError(f"items is a list of 1 to {MAX_ITEMS} {{category, target}}")
    seen, out = set(), []
    for x in it:
        if not isinstance(x, dict) or set(x) - {"category", "target"}:
            raise OpError("each item is {category, target}")
        c = _text(x.get("category"), "category")
        if c in seen:
            raise OpError("a category appears twice")
        seen.add(c)
        out.append({"category": c, "target": money(x.get("target"), "target")})
    return {"items": out, **({"rev": str(a["rev"])} if a.get("rev") else {})}


def _plan_apply(defs: List[EnvDef], items) -> List[EnvDef]:
    work, out = list(defs), []
    for x in items:
        cur = next((d for d in work if not d.archived and x["category"] in d.category_ids), None)
        if cur is None:
            new = EnvDef("", x["category"], (x["category"],), x["target"], "flexible", "none", None, False, len(work))
            check_categories(work, new)
            work.append(new)
        else:
            new = replace(cur, target_cents=x["target"])
            work = [new if d.id == cur.id else d for d in work]
        out.append(new)
    return out


async def p_apply(ctx, person, a):
    st, defs, ov = await _state(ctx, person)
    lines = []
    for x in a["items"]:
        cur = next((d for d in defs if not d.archived and x["category"] in d.category_ids), None)
        lines.append(f"{x['category']}: {fmt(cur.target_cents) if cur else 'no limit'} -> {fmt(x['target'])}")
    _plan_apply(defs, a["items"])
    return Prepared(_rev([vars(d) for d in defs], ov), "Suggested limits (from the last three full months): " + "; ".join(lines) + ".")


async def e_apply(ctx, person, a):
    st, defs, ov = await _state(ctx, person)
    plan = _plan_apply(defs, a["items"])
    if all(n.id and n in defs for n in plan):
        return "Already in place."
    if a.get("rev") != _rev([vars(d) for d in defs], ov):
        raise StaleRequest("the limits changed since the request")
    for n in plan:
        await st.save(person, n)
    await _audit(ctx, person, f"limits_apply_suggested n={len(plan)}")
    return f"{len(plan)} limit(s) saved."


# ── plan_setting_set ────────────────────────────────────────────────────────

def v_setting(a):
    a = dict(a)
    rev = a.pop("rev", None)
    if not a or set(a) - set(SETTING_KEYS):
        raise OpError("plan_setting_set changes: " + ", ".join(SETTING_KEYS))
    try:
        out = clean(a)
    except ValueError as e:
        raise OpError(str(e)) from None
    return {**out, **({"rev": str(rev)} if rev else {})}


async def p_setting(ctx, person, a):
    cur = await (await ctx.get("settings")).get(person)
    patch = {k: v for k, v in a.items() if k != "rev"}
    return Prepared(_rev(vars(cur)), "Plan settings: " + "; ".join(f"{k} {getattr(cur, k)} -> {v}" for k, v in patch.items()) + ".")


async def e_setting(ctx, person, a):
    ss = await ctx.get("settings")
    cur = await ss.get(person)
    patch = {k: v for k, v in a.items() if k != "rev"}
    if all(getattr(cur, k) == v for k, v in patch.items()):
        return "Already in place."
    if a.get("rev") != _rev(vars(cur)):
        raise StaleRequest("the settings changed since the request")
    await ss.put(person, patch)
    await ss.audit(ctx.actor, person, "plan_setting_set " + ",".join(sorted(patch)))
    return "The settings are saved."


OPS = {o.name: registry.register_op(o) for o in (
    Op("limit_set", v_limit_set, p_limit_set, e_limit_set),
    Op("limit_archive", v_limit_archive, p_limit_archive, e_limit_archive),
    Op("rollover_set", v_rollover_set, p_rollover_set, e_rollover_set),
    Op("limits_apply_suggested", v_apply, p_apply, e_apply),
    Op("plan_setting_set", v_setting, p_setting, e_setting))}
