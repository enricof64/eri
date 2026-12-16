# SPDX-License-Identifier: MPL-2.0
"""The approved writes of `finance_rule_write` (SPEC 943.10, 943.11): rule_add, rule_update, rule_delete, category_set,
category_apply_batch, merchant_define, merchant_alias_delete, subscription_set. Importing this module registers the stores 'rules'
and 'subs' and the eight ops.

Each op: `validate` (safe sentences), `prepare` (the CURRENT `rev` of what it touches + a preview with the dry-run count or the match
count), `execute` (refuses with StaleRequest when the rev moved; IDEMPOTENT: the same frozen arguments twice change nothing twice).
Facts are never rewritten: a category is an overlay row, a definition is a profile + alias, a rule is a row; deleting them restores today."""
from __future__ import annotations

import hashlib
import json
import re
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from . import categoriser as CAT, registry, rules as R, store_rules, store_subs   # noqa: F401  (the imports register the stores)
from .merchants import normalise, preview_definition
from .opsbase import Ctx, Op, OpError, Prepared, StaleRequest
from .store_subs import KINDS, STATES
from .types import PlanTx, to_plan_txs

MAX_BATCH = 25
ACTIONS = ("confirm", "dismiss", "pause", "resume", "end", "rename", "cadence_hint")
_ID = re.compile(r"^[A-Za-z0-9_.:@\-]{1,100}$")


def _rev(*parts: Any) -> str:
    return hashlib.sha1(json.dumps(parts, sort_keys=True, default=str).encode()).hexdigest()[:16]


def _text(v: Any, n: int, what: str, required: bool = True) -> str:
    s = re.sub(r"[\x00-\x1f\x7f]", " ", str(v or "")).strip()
    if required and not s:
        raise OpError(f"{what} is required")
    if len(s) > n:
        raise OpError(f"{what} is at most {n} characters")
    return s


def _int(v: Any, what: str, lo: int, hi: int) -> int:
    if isinstance(v, bool) or not isinstance(v, int) or not lo <= v <= hi:
        raise OpError(f"{what} is a whole number from {lo} to {hi}")
    return v


def _cents(v: Any, what: str) -> int:
    try:
        f = float(v)
    except (TypeError, ValueError):
        raise OpError(f"{what} is a number") from None
    if f < 0 or f > 1e7:
        raise OpError(f"{what} is between 0 and 10,000,000")
    return int(round(f * 100))


def _only(a: Dict[str, Any], allowed: tuple, what: str) -> None:
    extra = set(a) - set(allowed) - {"rev"}
    if extra:
        raise OpError(f"{what}: unknown field {sorted(extra)[0]}")


def _rev_arg(a: Dict[str, Any]) -> Dict[str, Any]:
    if "rev" in a:
        _text(a["rev"], 64, "rev")
    return {"rev": a["rev"]} if "rev" in a else {}


async def _txs(ctx: Ctx, person: str) -> List[PlanTx]:
    return to_plan_txs(await ctx.txs(person))


async def _audit(ctx: Ctx, person: str, action: str) -> None:
    st = ctx._stores.get("settings")
    if st is not None:
        await st.audit(ctx.actor, person, action)


def _need_rev(args: Dict[str, Any], now_rev: str) -> None:
    if not args.get("rev"):
        raise OpError("the request carries no revision: ask for a preview first")
    if args["rev"] != now_rev:
        raise StaleRequest("the data changed since the request was made: nothing was written")


# ── rules ───────────────────────────────────────────────────────────────────

def _rules_rev(rs) -> str:
    return _rev([(r.id, r.category, r.conditions, r.priority, r.enabled, r.mode, r.origin) for r in rs])


def _cond_from(a: Dict[str, Any]) -> Dict[str, Any]:
    if a.get("conditions") is not None:
        try:
            return R.validate(a["conditions"])
        except R.RuleError as e:
            raise OpError(str(e)) from None
    if a.get("merchant"):
        m = normalise(str(a["merchant"]))
        return {"merchant": m.key or _text(a["merchant"], 80, "merchant")}
    raise OpError("give conditions or a merchant")


def _v_rule_add(a: Dict[str, Any]) -> Dict[str, Any]:
    _only(a, ("category", "conditions", "merchant", "priority"), "rule_add")
    out = {"category": _text(a.get("category"), 60, "category"), "conditions": _cond_from(a),
           "priority": _int(a.get("priority", 100), "priority", 1, 1000)}
    return {**out, **_rev_arg(a)}


async def _p_rule_add(ctx: Ctx, person: str, a: Dict[str, Any]) -> Prepared:
    st = await ctx.get("rules")
    rs = await st.rules(person)
    dr = R.dry_run(R.Rule(0, person, a["category"], a["conditions"], a["priority"], "person"), await _txs(ctx, person), rs, await st.overrides(person))
    return Prepared(_rules_rev(rs), f"New rule: movements matching it go to «{a['category']}». Dry run on your past movements: "
                    f"{dr['matched']} match, {dr['changed']} would change category, {dr['kept']} keep your own category.")


async def _e_rule_add(ctx: Ctx, person: str, a: Dict[str, Any]) -> str:
    st = await ctx.get("rules")
    rs = await st.rules(person)
    if any(r.category == a["category"] and r.conditions == a["conditions"] for r in rs):
        return "The rule already exists."
    _need_rev(a, _rules_rev(rs))
    i = await st.add_rule(person, a["category"], a["conditions"], a["priority"], "person", "apply")
    await _audit(ctx, person, f"rule_add:{i}")
    return "The rule is saved."


def _v_rule_update(a: Dict[str, Any]) -> Dict[str, Any]:
    _only(a, ("rule_id", "category", "conditions", "priority", "enabled", "mode"), "rule_update")
    out: Dict[str, Any] = {"rule_id": _int(a.get("rule_id"), "rule_id", 1, 2**31)}
    if "category" in a:
        out["category"] = _text(a["category"], 60, "category")
    if "conditions" in a:
        out["conditions"] = _cond_from({"conditions": a["conditions"]})
    if "priority" in a:
        out["priority"] = _int(a["priority"], "priority", 1, 1000)
    if "enabled" in a:
        if not isinstance(a["enabled"], bool):
            raise OpError("enabled is true or false")
        out["enabled"] = a["enabled"]
    if "mode" in a:
        if a["mode"] not in R.MODES:
            raise OpError("mode is apply or ask")
        out["mode"] = a["mode"]
    if len(out) == 1:
        raise OpError("nothing to change")
    return {**out, **_rev_arg(a)}


def _patch(a: Dict[str, Any]) -> Dict[str, Any]:
    return {k: v for k, v in a.items() if k in ("category", "conditions", "priority", "enabled", "mode")}


async def _p_rule_update(ctx: Ctx, person: str, a: Dict[str, Any]) -> Prepared:
    st = await ctx.get("rules")
    rs = await st.rules(person)
    cur = next((r for r in rs if r.id == a["rule_id"]), None)
    if cur is None:
        raise OpError("that rule does not exist")
    from dataclasses import replace
    new = replace(cur, **_patch(a))
    dr = R.dry_run(new, await _txs(ctx, person), rs, await st.overrides(person))
    return Prepared(_rules_rev(rs), f"Change a rule (now «{cur.category}», priority {cur.priority}). After the change {dr['matched']} past "
                    f"movements match it and {dr['changed']} would change category.")


async def _e_rule_update(ctx: Ctx, person: str, a: Dict[str, Any]) -> str:
    st = await ctx.get("rules")
    rs = await st.rules(person)
    cur = next((r for r in rs if r.id == a["rule_id"]), None)
    if cur is None:
        raise OpError("that rule does not exist")
    patch = _patch(a)
    if all(getattr(cur, k) == v for k, v in patch.items()):
        return "The rule was already like that."
    _need_rev(a, _rules_rev(rs))
    await st.update_rule(person, a["rule_id"], patch)
    await _audit(ctx, person, f"rule_update:{a['rule_id']}")
    return "The rule is changed."


def _v_rule_delete(a: Dict[str, Any]) -> Dict[str, Any]:
    _only(a, ("rule_id",), "rule_delete")
    return {"rule_id": _int(a.get("rule_id"), "rule_id", 1, 2**31), **_rev_arg(a)}


async def _p_rule_delete(ctx: Ctx, person: str, a: Dict[str, Any]) -> Prepared:
    st = await ctx.get("rules")
    rs = await st.rules(person)
    cur = next((r for r in rs if r.id == a["rule_id"]), None)
    if cur is None:
        raise OpError("that rule does not exist")
    n = sum(1 for t in await _txs(ctx, person) if R.matches(cur, t))
    return Prepared(_rules_rev(rs), f"Delete the rule for «{cur.category}». It matches {n} past movements, which keep the categories they have "
                    "now unless another rule applies.")


async def _e_rule_delete(ctx: Ctx, person: str, a: Dict[str, Any]) -> str:
    st = await ctx.get("rules")
    rs = await st.rules(person)
    if not any(r.id == a["rule_id"] for r in rs):
        return "The rule is already gone."
    _need_rev(a, _rules_rev(rs))
    await st.delete_rule(person, a["rule_id"])
    await _audit(ctx, person, f"rule_delete:{a['rule_id']}")
    return "The rule is deleted."


# ── categories ──────────────────────────────────────────────────────────────

def _v_category_set(a: Dict[str, Any]) -> Dict[str, Any]:
    _only(a, ("tx_id", "category", "always"), "category_set")
    tx = _text(a.get("tx_id"), 100, "tx_id")
    if not _ID.match(tx):
        raise OpError("tx_id is a movement id")
    out = {"tx_id": tx, "category": _text(a.get("category"), 60, "category"), "always": bool(a.get("always", False))}
    return {**out, **_rev_arg(a)}


async def _cat_rev(ctx: Ctx, person: str, ids: List[str]) -> str:
    st = await ctx.get("rules")
    own = await st.overrides(person)
    return _rev({i: own.get(i) for i in ids}, _rules_rev(await st.rules(person)))


async def _p_category_set(ctx: Ctx, person: str, a: Dict[str, Any]) -> Prepared:
    txs = {t.id: t for t in await _txs(ctx, person)}
    if a["tx_id"] not in txs:
        raise OpError("that movement was not found")
    st = await ctx.get("rules")
    msg = f"Put this movement in «{a['category']}» (your own category: it wins over every rule)."
    if a["always"]:
        t = txs[a["tx_id"]]
        pr = CAT.propose_rule(CAT.key_of(t), a["category"], datetime.now(timezone.utc), await st.corrections(person), list(txs.values()),
                              await st.rules(person), await st.overrides(person), t.cents)
        msg += (f" And a rule «always {a['category']}» for this merchant{' (it will ask each time)' if pr.mode == 'ask' else ''}: "
                f"{pr.preview['matched']} past movements match, {pr.preview['changed']} would change.")
    return Prepared(await _cat_rev(ctx, person, [a["tx_id"]]), msg)


async def _set_one(ctx: Ctx, person: str, st, txs: Dict[str, PlanTx], tx_id: str, category: str, always: bool) -> bool:
    own = await st.overrides(person)
    changed = own.get(tx_id) != category
    if changed:
        await st.set_override(person, tx_id, category)
        t = txs.get(tx_id)
        if t is not None and CAT.key_of(t):
            await st.add_correction(person, CAT.key_of(t), category, datetime.now(timezone.utc))
    if always and tx_id in txs:
        t = txs[tx_id]
        rs = await st.rules(person)
        pr = CAT.propose_rule(CAT.key_of(t), category, datetime.now(timezone.utc), await st.corrections(person), list(txs.values()), rs,
                              await st.overrides(person), t.cents)
        if not any(r.conditions == pr.conditions and r.category == category for r in rs):
            await st.add_rule(person, category, pr.conditions, 100, "learned", pr.mode)
            changed = True
    return changed


async def _e_category_set(ctx: Ctx, person: str, a: Dict[str, Any]) -> str:
    st = await ctx.get("rules")
    txs = {t.id: t for t in await _txs(ctx, person)}
    if a["tx_id"] not in txs:
        raise OpError("that movement was not found")
    if (await st.overrides(person)).get(a["tx_id"]) == a["category"] and not a["always"]:
        return "The movement already has that category."
    _need_rev(a, await _cat_rev(ctx, person, [a["tx_id"]]))
    await _set_one(ctx, person, st, txs, a["tx_id"], a["category"], a["always"])
    await _audit(ctx, person, "category_set")
    return "The category is set."


def _v_batch(a: Dict[str, Any]) -> Dict[str, Any]:
    _only(a, ("items",), "category_apply_batch")
    items = a.get("items")
    if not isinstance(items, list) or not 1 <= len(items) <= MAX_BATCH:
        raise OpError(f"items is a list of 1 to {MAX_BATCH} movements")
    clean, seen = [], set()
    for it in items:
        if not isinstance(it, dict) or set(it) - {"tx_id", "category"}:
            raise OpError("each item has tx_id and category")
        tx = _text(it.get("tx_id"), 100, "tx_id")
        if not _ID.match(tx):
            raise OpError("tx_id is a movement id")
        if tx in seen:
            continue
        seen.add(tx)
        clean.append({"tx_id": tx, "category": _text(it.get("category"), 60, "category")})
    return {"items": clean, **_rev_arg(a)}


async def _p_batch(ctx: Ctx, person: str, a: Dict[str, Any]) -> Prepared:
    have = {t.id for t in await _txs(ctx, person)}
    missing = [i for i in a["items"] if i["tx_id"] not in have]
    if missing:
        raise OpError(f"{len(missing)} of the movements were not found")
    cats = sorted({i["category"] for i in a["items"]})
    return Prepared(await _cat_rev(ctx, person, [i["tx_id"] for i in a["items"]]),
                    f"Set your own category on {len(a['items'])} movements ({', '.join('«' + c + '»' for c in cats[:6])}).")


async def _e_batch(ctx: Ctx, person: str, a: Dict[str, Any]) -> str:
    st = await ctx.get("rules")
    own = await st.overrides(person)
    todo = [i for i in a["items"] if own.get(i["tx_id"]) != i["category"]]
    if not todo:
        return "All of them already have those categories."
    _need_rev(a, await _cat_rev(ctx, person, [i["tx_id"] for i in a["items"]]))
    txs = {t.id: t for t in await _txs(ctx, person)}
    for i in todo:
        await _set_one(ctx, person, st, txs, i["tx_id"], i["category"], False)
    await _audit(ctx, person, f"category_apply_batch:{len(todo)}")
    return f"{len(todo)} categories are set."


# ── merchant definitions ────────────────────────────────────────────────────

def _v_merchant_define(a: Dict[str, Any]) -> Dict[str, Any]:
    _only(a, ("name", "kind", "key", "tx_id", "service_group", "category", "account", "amount_min", "amount_max", "direction"), "merchant_define")
    out: Dict[str, Any] = {"name": _text(a.get("name"), 80, "name"), "kind": a.get("kind", "other")}
    if out["kind"] not in KINDS:
        raise OpError("kind is one of " + ", ".join(KINDS))
    if bool(a.get("key")) == bool(a.get("tx_id")):
        raise OpError("give the merchant key or one movement id")
    if a.get("key"):
        out["key"] = _text(a["key"], 80, "key")
    else:
        out["tx_id"] = _text(a["tx_id"], 100, "tx_id")
        if not _ID.match(out["tx_id"]):
            raise OpError("tx_id is a movement id")
    for k, n in (("service_group", 60), ("category", 60)):
        if a.get(k):
            out[k] = _text(a[k], n, k)
    if a.get("account"):
        out["account"] = _text(a["account"], 100, "account")
        if not _ID.match(out["account"]):
            raise OpError("account is an account id")
    for k in ("amount_min", "amount_max"):
        if a.get(k) is not None:
            out[k] = _cents(a[k], k) / 100.0
    if "amount_min" in out and "amount_max" in out and out["amount_min"] > out["amount_max"]:
        raise OpError("amount_min is above amount_max")
    if a.get("direction"):
        if a["direction"] not in ("in", "out"):
            raise OpError("direction is in or out")
        out["direction"] = a["direction"]
    return {**out, **_rev_arg(a)}


async def _resolve_key(ctx: Ctx, person: str, a: Dict[str, Any]):
    txs = await _txs(ctx, person)
    if "tx_id" in a:
        t = next((x for x in txs if x.id == a["tx_id"]), None)
        if t is None:
            raise OpError("that movement was not found")
        key = normalise(t.desc or t.merchant).key
        if not key:
            raise OpError("this payment has no merchant (a transfer to a person is never defined as one)")
    else:
        key = normalise(a["key"]).key or a["key"]
    return key, txs


def _match(a: Dict[str, Any]) -> Dict[str, Any]:
    m: Dict[str, Any] = {}
    if a.get("account"):
        m["account"] = a["account"]
    if "amount_min" in a:
        m["min_cents"] = int(round(a["amount_min"] * 100))
    if "amount_max" in a:
        m["max_cents"] = int(round(a["amount_max"] * 100))
    if a.get("direction"):
        m["direction"] = a["direction"]
    return m


async def _subs_rev(ctx: Ctx, person: str) -> str:
    st = await ctx.get("subs")
    return _rev([(x.id, x.key, x.match, x.merchant_id) for x in await st.aliases(person)], [(p.id, p.name, p.kind) for p in await st.profiles(person)],
                [(i.sid, i.state, i.user_label, i.flags) for i in await st.items(person)])


async def _p_merchant_define(ctx: Ctx, person: str, a: Dict[str, Any]) -> Prepared:
    key, txs = await _resolve_key(ctx, person, a)
    m = _match(a)
    pv = preview_definition(txs, key, m.get("account", ""), m.get("min_cents"), m.get("max_cents"), m.get("direction", ""))
    return Prepared(await _subs_rev(ctx, person),
                    f"Teach ERI that payments to «{a['name']}» ({a['kind']}) are this merchant. It matches {pv['count']} past payments and every "
                    "future one that reads the same" + (" within the account and amount range you gave" if m else "") +
                    ". Only the name, if you allow web lookups, is looked up on the web: never an amount or an account.")


async def _e_merchant_define(ctx: Ctx, person: str, a: Dict[str, Any]) -> str:
    st = await ctx.get("subs")
    key, _txs_ = await _resolve_key(ctx, person, a)
    m = _match(a)
    profs = {p.id: p for p in await st.profiles(person)}
    for al in await st.aliases(person):
        p = profs.get(al.merchant_id)
        if al.key == key and al.match == m and p is not None and p.name == a["name"] and p.kind == a["kind"]:
            return "ERI already knows this merchant."
    _need_rev(a, await _subs_rev(ctx, person))
    pid = await st.add_profile(person, {"name": a["name"], "kind": a["kind"], "service_group": a.get("service_group", ""),
                                        "category": a.get("category", ""), "origin": "person", "confidence": 1.0})
    await st.add_alias(person, key, m, pid, "person")
    await _audit(ctx, person, f"merchant_define:{pid}")
    return "ERI will recognise this merchant, past and future payments."


def _v_alias_delete(a: Dict[str, Any]) -> Dict[str, Any]:
    _only(a, ("alias_id",), "merchant_alias_delete")
    return {"alias_id": _int(a.get("alias_id"), "alias_id", 1, 2**31), **_rev_arg(a)}


async def _p_alias_delete(ctx: Ctx, person: str, a: Dict[str, Any]) -> Prepared:
    st = await ctx.get("subs")
    al = next((x for x in await st.aliases(person) if x.id == a["alias_id"]), None)
    if al is None:
        raise OpError("that definition does not exist")
    n = preview_definition(await _txs(ctx, person), al.key, al.match.get("account", ""), al.match.get("min_cents"), al.match.get("max_cents"),
                           al.match.get("direction", ""))["count"]
    return Prepared(await _subs_rev(ctx, person), f"Delete this definition. {n} past payments go back to the generic merchant name.")


async def _e_alias_delete(ctx: Ctx, person: str, a: Dict[str, Any]) -> str:
    st = await ctx.get("subs")
    if not any(x.id == a["alias_id"] for x in await st.aliases(person)):
        return "The definition is already gone."
    _need_rev(a, await _subs_rev(ctx, person))
    await st.delete_alias(person, a["alias_id"])
    await _audit(ctx, person, f"merchant_alias_delete:{a['alias_id']}")
    return "The definition is deleted."


# ── the state of a subscription ─────────────────────────────────────────────

def _v_sub_set(a: Dict[str, Any]) -> Dict[str, Any]:
    _only(a, ("sid", "action", "label", "cadence"), "subscription_set")
    out = {"sid": _text(a.get("sid"), 24, "sid"), "action": a.get("action")}
    if out["action"] not in ACTIONS:
        raise OpError("action is one of " + ", ".join(ACTIONS))
    if out["action"] == "rename":
        out["label"] = _text(a.get("label"), 60, "label")
    if out["action"] == "cadence_hint":
        from .subscriptions import _C
        if a.get("cadence") not in _C:
            raise OpError("cadence is one of " + ", ".join(_C))
        out["cadence"] = a["cadence"]
    return {**out, **_rev_arg(a)}


_STATE = {"confirm": "active", "dismiss": "dismissed", "pause": "paused", "resume": "active", "end": "ended"}


async def _stream_of(ctx: Ctx, person: str, sid: str):
    from .read_subs import detect_for
    from datetime import date
    st = await ctx.get("subs")
    d = await detect_for(st, person, await _txs(ctx, person), _today(ctx))
    s = next((x for x in d["streams"] if x.sid == sid), None)
    if s is None:
        raise OpError("that recurring payment was not found")
    return s


def _today(ctx: Ctx):
    from datetime import date
    f = getattr(ctx, "today", None)
    return f() if callable(f) else date.today()


async def _p_sub_set(ctx: Ctx, person: str, a: Dict[str, Any]) -> Prepared:
    s = await _stream_of(ctx, person, a["sid"])
    what = {"confirm": "Confirm", "dismiss": "Dismiss (stop listing)", "pause": "Mark as paused", "resume": "Mark as active again",
            "end": "Mark as ended", "rename": "Rename", "cadence_hint": "Set the expected interval of"}[a["action"]]
    return Prepared(await _subs_rev(ctx, person), f"{what} the recurring payment «{s.display}». Nothing is changed at the merchant or the bank.")


async def _e_sub_set(ctx: Ctx, person: str, a: Dict[str, Any]) -> str:
    from .store_subs import Item
    from dataclasses import replace
    st = await ctx.get("subs")
    s = await _stream_of(ctx, person, a["sid"])
    cur = next((i for i in await st.items(person) if i.sid == a["sid"]), None) or Item(
        s.sid, person, s.key, s.account, s.cadence, s.direction, "active", "", {}, s.origin, s.merchant_id, s.last_amount,
        s.first_seen.isoformat(), s.last_seen.isoformat(), s.next_due.isoformat() if s.next_due else "", s.confidence)
    new = cur
    if a["action"] in _STATE:
        new = replace(cur, state=_STATE[a["action"]], flags={**cur.flags, **({"confirmed": True} if a["action"] == "confirm" else {})})
    elif a["action"] == "rename":
        new = replace(cur, user_label=a["label"])
    else:
        new = replace(cur, flags={**cur.flags, "cadence_hint": a["cadence"]})
    existing = next((i for i in await st.items(person) if i.sid == a["sid"]), None)
    if existing is not None and (existing.state, existing.user_label, existing.flags) == (new.state, new.user_label, new.flags):
        return "It was already like that."
    _need_rev(a, await _subs_rev(ctx, person))
    await st.put_item(person, new)
    await _audit(ctx, person, f"subscription_set:{a['action']}")
    return "Done."


for _n, _v, _p, _e in (("rule_add", _v_rule_add, _p_rule_add, _e_rule_add), ("rule_update", _v_rule_update, _p_rule_update, _e_rule_update),
                       ("rule_delete", _v_rule_delete, _p_rule_delete, _e_rule_delete), ("category_set", _v_category_set, _p_category_set, _e_category_set),
                       ("category_apply_batch", _v_batch, _p_batch, _e_batch), ("merchant_define", _v_merchant_define, _p_merchant_define, _e_merchant_define),
                       ("merchant_alias_delete", _v_alias_delete, _p_alias_delete, _e_alias_delete), ("subscription_set", _v_sub_set, _p_sub_set, _e_sub_set)):
    registry.register_op(Op(_n, _v, _p, _e))
RULE_OPS = ("rule_add", "rule_update", "rule_delete", "category_set", "category_apply_batch", "merchant_define", "merchant_alias_delete", "subscription_set")
